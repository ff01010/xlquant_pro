[CmdletBinding()]
param(
  [string]$QmtPython = 'C:\Users\zhongying\AppData\Local\Programs\Python\Python310\python.exe',
  [string]$QmtHost = '127.0.0.1',
  [ValidateRange(1, 65535)]
  [int]$QmtPort = 58611,
  [string]$TargetTradeDate = '',
  [string]$BackendContainer = 'xlquant_pro-backend-1',
  [int]$MaxAttempts = 1,
  [int]$RetrySeconds = 300
)

$ErrorActionPreference = 'Stop'
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$logDirectory = Join-Path $repositoryRoot 'var\log'
$failureLogPath = Join-Path $logDirectory 'ashare_post_close_recovery_error.log'
$mutex = [System.Threading.Mutex]::new($false, 'XLQuant-AsharePostCloseRecovery')
$lockAcquired = $false
$locationPushed = $false
$transcriptStarted = $false

function Get-LastJsonLine {
  param([string[]]$Lines)

  $line = $Lines | Where-Object { $_ -match '^\s*\{' } | Select-Object -Last 1
  if ($null -eq $line) {
    throw "No JSON result: $($Lines -join [Environment]::NewLine)"
  }
  return $line | ConvertFrom-Json
}

function Invoke-NativeCommand {
  param(
    [string]$FilePath,
    [string[]]$Arguments
  )

  $previousErrorActionPreference = $ErrorActionPreference
  try {
    # 原生命令的 stderr 在 Windows PowerShell 5 中会被包装为 ErrorRecord；
    # 合并后按退出码判断，既保留 QMT 下载进度，也避免丢失真实 traceback。
    $ErrorActionPreference = 'Continue'
    $combinedOutput = @(& $FilePath @Arguments 2>&1)
    $exitCode = $LASTEXITCODE
    $output = @($combinedOutput | ForEach-Object { $_.ToString() })
    return [pscustomobject]@{
      ExitCode = $exitCode
      Output = $output
      ErrorOutput = @()
    }
  } finally {
    $ErrorActionPreference = $previousErrorActionPreference
  }
}

function Invoke-BackendPython {
  param([string]$Code)

  $execution = Invoke-NativeCommand 'docker' @('exec', $BackendContainer, '/app/.venv/bin/python', '-c', $Code)
  if ($execution.ExitCode -ne 0) {
    $detail = @($execution.Output) + @($execution.ErrorOutput)
    throw "Backend container command failed: $($detail -join [Environment]::NewLine)"
  }
  return $execution.Output
}

function Test-TcpEndpoint {
  param(
    [string]$HostName,
    [int]$Port,
    [int]$TimeoutMilliseconds = 5000
  )

  $client = [System.Net.Sockets.TcpClient]::new()
  try {
    $pending = $client.BeginConnect($HostName, $Port, $null, $null)
    if (-not $pending.AsyncWaitHandle.WaitOne($TimeoutMilliseconds)) {
      return $false
    }
    $client.EndConnect($pending)
    return $client.Connected
  } catch {
    return $false
  } finally {
    $client.Dispose()
  }
}

function Get-DailyHealth {
  param([string]$RequestedTradeDate)

  $code = @'
import asyncio
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from src.server.services.ashare_data_sync_service import AshareDataWriter

async def main():
  requested = '__TARGET_TRADE_DATE__'
  now = datetime.now(ZoneInfo('Asia/Shanghai'))
  requested_date = date.fromisoformat(requested) if requested else now.date()
  if not requested and now.time() < time(15, 30):
    requested_date -= timedelta(days=1)
  writer = AshareDataWriter()
  health = await writer.health(requested_date)
  target = date.fromisoformat(health.detail['expected_trade_date'])
  if not requested and target != requested_date:
    health = await writer.health(target)
  print(json.dumps({'healthy': health.healthy, 'detail': health.detail}, default=str))

asyncio.run(main())
'@
  $code = $code.Replace('__TARGET_TRADE_DATE__', $RequestedTradeDate)
  return Get-LastJsonLine (Invoke-BackendPython $code)
}

function Invoke-DailyRecovery {
  $code = @'
import asyncio
import json
from src.server.services.ashare_data_sync_service import AshareDataSyncService

async def main():
  result = await AshareDataSyncService.get_instance().run_once('host_post_close_recovery')
  print(json.dumps(result, default=str))

asyncio.run(main())
'@
  return Get-LastJsonLine (Invoke-BackendPython $code)
}

function Invoke-FormalSelection {
  param([string]$TradeDate)

  $code = @"
import asyncio
import json
from datetime import date
from src.server.services.stock_selection_service import StockSelectionService

async def main():
  result = await StockSelectionService().run(date.fromisoformat('$TradeDate'))
  print(json.dumps(result, default=str))

asyncio.run(main())
"@
  return Get-LastJsonLine (Invoke-BackendPython $code)
}

function Get-SmallCapMonthEndState {
  param([string]$TradeDate)

  $code = @'
import asyncio
import json
from datetime import date
from src.server.services.small_cap_repository import SmallCapRepository

async def main():
  trade_date = date.fromisoformat('__TRADE_DATE__')
  repository = SmallCapRepository()
  next_rows = await repository._fetchall('''
    SELECT MIN(trade_date) AS next_trade_date
    FROM market.dim_trade_calendar
    WHERE is_open AND trade_date>%s
  ''', (trade_date,))
  next_trade_date = next_rows[0]['next_trade_date']
  is_month_end = next_trade_date is not None and next_trade_date.month != trade_date.month
  completed_rows = await repository._fetchall('''
    SELECT EXISTS(
      SELECT 1
      FROM model.small_cap_research_run AS run
      WHERE run.status='completed'
        AND run.strategy_version='v1-secondary-research'
        AND run.methodology->>'validation_status'='validated'
        AND run.end_date=%s
    ) AS completed
  ''', (trade_date,))
  print(json.dumps({
    'trade_date': trade_date,
    'next_trade_date': next_trade_date,
    'is_month_end': is_month_end,
    'completed': completed_rows[0]['completed'],
  }, default=str))

asyncio.run(main())
'@
  $code = $code.Replace('__TRADE_DATE__', $TradeDate)
  return Get-LastJsonLine (Invoke-BackendPython $code)
}

function Get-RecoveryCompletionState {
  param([string]$TradeDate)

  $code = @'
import asyncio
import json
from src.server.services.stock_selection_repository import StockSelectionRepository

async def main():
  repository = StockSelectionRepository()
  rows = await repository._fetchall('''
    WITH params AS (
      SELECT %s::date AS trade_date
    ), calendar AS (
      SELECT MIN(calendar.trade_date) AS next_trade_date
      FROM market.dim_trade_calendar AS calendar
      CROSS JOIN params
      WHERE calendar.is_open AND calendar.trade_date>params.trade_date
    )
    SELECT
      EXISTS(
        SELECT 1 FROM model.stock_selection_run AS run
        CROSS JOIN params
        WHERE run.strategy_key='trend_strength'
          AND run.status='completed'
          AND run.trade_date=params.trade_date
      ) AS stock_selection_completed,
      (
        calendar.next_trade_date IS NULL
        OR date_trunc('month', calendar.next_trade_date)=date_trunc('month', params.trade_date)
        OR EXISTS(
          SELECT 1 FROM model.small_cap_research_run AS run
          WHERE run.status='completed'
            AND run.strategy_version='v1-secondary-research'
            AND run.methodology->>'validation_status'='validated'
            AND run.end_date=params.trade_date
        )
      ) AS small_cap_completed,
      EXISTS(
        SELECT 1 FROM model.net_profit_gap_research_run AS run
        WHERE run.status='completed'
          AND run.recommended_variant IS NOT NULL
          AND run.end_date=params.trade_date
      ) AS net_profit_gap_completed
    FROM params CROSS JOIN calendar
  ''', ('__TRADE_DATE__',))
  state = rows[0]
  state['ready'] = all((
    state['stock_selection_completed'],
    state['small_cap_completed'],
    state['net_profit_gap_completed'],
  ))
  print(json.dumps(state, default=str))

asyncio.run(main())
'@
  $code = $code.Replace('__TRADE_DATE__', $TradeDate)
  return Get-LastJsonLine (Invoke-BackendPython $code)
}

function Invoke-SmallCapMonthlySelection {
  param([string]$TradeDate)

  $state = Get-SmallCapMonthEndState $TradeDate
  if (-not $state.is_month_end) {
    return [pscustomobject]@{ status = 'skipped'; reason = 'not_month_end' }
  }
  if ($state.completed) {
    return [pscustomobject]@{ status = 'skipped'; reason = 'already_completed' }
  }
  $execution = Invoke-NativeCommand 'docker' @(
    'exec', '-e', 'PYTHONPATH=/app', '-w', '/app', $BackendContainer,
    '/app/.venv/bin/python', 'scripts/run_small_cap_strategy_research.py',
    '--study', 'secondary', '--end-date', $TradeDate
  )
  if ($execution.ExitCode -ne 0) {
    $detail = @($execution.Output) + @($execution.ErrorOutput)
    throw "Small-cap monthly selection failed: $($detail -join [Environment]::NewLine)"
  }
  $completedState = Get-SmallCapMonthEndState $TradeDate
  if (-not $completedState.completed) {
    throw "Small-cap monthly selection did not create a validated result for ${TradeDate}"
  }
  return [pscustomobject]@{ status = 'completed'; trade_date = $TradeDate }
}

function Get-NetProfitGapDailyState {
  param([string]$TradeDate)

  $code = @'
import asyncio
import json
from src.server.services.net_profit_gap_repository import NetProfitGapRepository

async def main():
  repository = NetProfitGapRepository()
  rows = await repository._fetchall('''
    SELECT EXISTS(
      SELECT 1 FROM model.net_profit_gap_research_run
      WHERE status='completed' AND end_date=%s AND recommended_variant IS NOT NULL
    ) AS completed
  ''', ('__TRADE_DATE__',))
  print(json.dumps({'trade_date': '__TRADE_DATE__', 'completed': rows[0]['completed']}))

asyncio.run(main())
'@
  $code = $code.Replace('__TRADE_DATE__', $TradeDate)
  return Get-LastJsonLine (Invoke-BackendPython $code)
}

function Invoke-NetProfitGapDailySelection {
  param([string]$TradeDate)

  $state = Get-NetProfitGapDailyState $TradeDate
  if ($state.completed) {
    return [pscustomobject]@{ status = 'skipped'; reason = 'already_completed' }
  }
  $resolvedDate = [datetime]::ParseExact($TradeDate, 'yyyy-MM-dd', $null)
  $quarterEndMonth = [int]([math]::Ceiling($resolvedDate.Month / 3.0) * 3)
  $quarterEnd = (Get-Date -Year $resolvedDate.Year -Month $quarterEndMonth -Day 1).AddMonths(1).AddDays(-1).ToString('yyyy-MM-dd')
  $periodStart = '{0}-12-31' -f ($resolvedDate.Year - 1)
  $reportingMonths = @(1, 2, 3, 4, 7, 8, 9, 10)
  $financialResult = @('{"status":"skipped","reason":"outside_reporting_season"}')
  if ($reportingMonths -contains $resolvedDate.Month) {
    if (-not (Test-TcpEndpoint -HostName $QmtHost -Port $QmtPort)) {
      throw "QMT API endpoint is unavailable for financial refresh: ${QmtHost}:$QmtPort"
    }
    $financialExecution = Invoke-NativeCommand $QmtPython @(
      (Join-Path $repositoryRoot 'scripts\sync_qmt_stock_financials.py'),
      '--backend-container', $BackendContainer,
      '--qmt-host', $QmtHost,
      '--qmt-port', [string]$QmtPort,
      '--start-date', ('{0}-01-01' -f ($resolvedDate.Year - 1)),
      '--end-date', $TradeDate
    )
    if ($financialExecution.ExitCode -ne 0) {
      $detail = @($financialExecution.Output) + @($financialExecution.ErrorOutput)
      throw "QMT financial synchronization failed: $($detail -join [Environment]::NewLine)"
    }
    $financialResult = @($financialExecution.Output)
  }
  $eventExecution = Invoke-NativeCommand $QmtPython @(
    (Join-Path $repositoryRoot 'scripts\sync_net_profit_gap_events.py'),
    '--backend-container', $BackendContainer,
    '--start-period', $periodStart,
    '--end-period', $quarterEnd
  )
  if ($eventExecution.ExitCode -ne 0) {
    $detail = @($eventExecution.Output) + @($eventExecution.ErrorOutput)
    throw "Net-profit-gap event synchronization failed: $($detail -join [Environment]::NewLine)"
  }
  $researchExecution = Invoke-NativeCommand 'docker' @(
    'exec', '-e', 'PYTHONPATH=/app', '-w', '/app', $BackendContainer,
    '/app/.venv/bin/python', 'scripts/run_net_profit_gap_strategy_research.py',
    '--start-date', '2021-01-12', '--end-date', $TradeDate
  )
  if ($researchExecution.ExitCode -ne 0) {
    $detail = @($researchExecution.Output) + @($researchExecution.ErrorOutput)
    throw "Net-profit-gap research failed: $($detail -join [Environment]::NewLine)"
  }
  $completedState = Get-NetProfitGapDailyState $TradeDate
  if (-not $completedState.completed) {
    throw "Net-profit-gap research did not create a completed result for ${TradeDate}"
  }
  return [pscustomobject]@{
    status = 'completed'
    trade_date = $TradeDate
    qmt_financial_sync = Get-LastJsonLine $financialResult
    earnings_event_sync = Get-LastJsonLine @($eventExecution.Output)
    research = Get-LastJsonLine @($researchExecution.Output)
  }
}

function Get-QmtHealth {
  param([string]$TradeDate)

  $code = @'
import asyncio
import json
from src.server.services.stock_selection_repository import StockSelectionRepository

async def main():
  repository = StockSelectionRepository()
  factor_rows = await repository._fetchall('''
    WITH target_prices AS (
      SELECT stock_code
      FROM market.raw_daily_price
      WHERE trade_date=%s
    ), target_factors AS (
      SELECT stock_code
      FROM market.stock_adjustment_factor_daily
      WHERE trade_date=%s
    )
    SELECT COUNT(target_prices.stock_code)=COUNT(target_factors.stock_code) AS ready,
           COUNT(target_factors.stock_code) AS factor_rows,
           COUNT(target_prices.stock_code) AS expected_symbols,
           %s::date AS max_trade_date
    FROM target_prices
    LEFT JOIN target_factors USING (stock_code)
  ''', ('__TRADE_DATE__', '__TRADE_DATE__', '__TRADE_DATE__'))
  factor = factor_rows[0]
  lifecycle_rows = await repository._fetchall('''
    WITH active AS (
      SELECT COUNT(*) AS count FROM market.dim_stock WHERE is_active
    ), latest_audit AS (
      SELECT detail::jsonb AS detail FROM app.data_quality_log
      WHERE check_name='qmt_stock_lifecycle_sync' AND status='pass'
      ORDER BY created_at DESC LIMIT 1
    ), synced AS (
      SELECT COUNT(*) AS count FROM market.stock_lifecycle_period WHERE data_source='qmt'
    )
    SELECT COALESCE((latest_audit.detail->>'queried_symbols')::integer=active.count
                    AND synced.count=active.count, false) AS ready,
           COALESCE((latest_audit.detail->>'queried_symbols')::integer, 0) AS queried_symbols,
           synced.count AS lifecycle_count
    FROM active LEFT JOIN latest_audit ON true CROSS JOIN synced
  ''', ())
  lifecycle = lifecycle_rows[0]
  akshare_rows = await repository._fetchall('''
    SELECT EXISTS(
      SELECT 1 FROM app.data_quality_log
      WHERE check_name='akshare_stock_lifecycle_sync' AND status='pass'
        AND run_date >= %s
    ) AS ready
  ''', ('__TRADE_DATE__',))
  akshare = akshare_rows[0]
  print(json.dumps({'factor': factor, 'lifecycle': lifecycle, 'akshare': akshare}, default=str))

asyncio.run(main())
'@
  $code = $code.Replace('__TRADE_DATE__', $TradeDate)
  return Get-LastJsonLine (Invoke-BackendPython $code)
}

function Invoke-DerivedAdjustmentFactorSync {
  param([string]$TradeDate)

  $code = @'
import asyncio
import json
from datetime import date
from src.server.services.ashare_data_sync_service import AshareDataWriter

async def main():
  trade_date = date.fromisoformat('__TRADE_DATE__')
  factor_rows = await AshareDataWriter().sync_adjustment_factors(trade_date)
  print(json.dumps({
    'status': 'completed',
    'trade_date': trade_date,
    'factor_rows': factor_rows,
    'data_source': 'exchange_pre_close_derived',
  }, default=str))

asyncio.run(main())
'@
  $code = $code.Replace('__TRADE_DATE__', $TradeDate)
  return Get-LastJsonLine (Invoke-BackendPython $code)
}

try {
  $lockAcquired = $mutex.WaitOne(0)
  if (-not $lockAcquired) {
    Write-Output '{"status":"skipped","reason":"already_running"}'
    exit 0
  }
  if (-not (Test-Path -LiteralPath $QmtPython)) {
    throw "QMT Python was not found: $QmtPython"
  }
  New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
  Start-Transcript -LiteralPath (Join-Path $logDirectory 'ashare_post_close_recovery.log') -Append | Out-Null
  $transcriptStarted = $true
  Push-Location $repositoryRoot
  $locationPushed = $true
  for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
    try {
      $factorResult = $null
      $health = Get-DailyHealth $TargetTradeDate
      $healthTradeDate = [string]$health.detail.expected_trade_date
      $pricesReady = (
        -not [string]::IsNullOrWhiteSpace($healthTradeDate) -and
        [string]$health.detail.latest_price_date -eq $healthTradeDate -and
        [int]$health.detail.today_stock_count -eq [int]$health.detail.active_stock_count
      )
      $factorsReady = (
        [int]$health.detail.today_adjustment_factor_count -eq
        [int]$health.detail.active_stock_count
      )
      if ($pricesReady -and -not $factorsReady) {
        $factorResult = @(
          ConvertTo-Json -Compress -InputObject (
            Invoke-DerivedAdjustmentFactorSync $healthTradeDate
          )
        )
        $health = Get-DailyHealth $TargetTradeDate
      }
      if (-not $health.healthy) {
        if (-not [string]::IsNullOrWhiteSpace($TargetTradeDate)) {
          throw "Daily bars are incomplete for requested trade date ${TargetTradeDate}: $($health.detail | ConvertTo-Json -Compress)"
        }
        $recovery = Invoke-DailyRecovery
        Write-Output ("Daily recovery result: " + ($recovery | ConvertTo-Json -Compress))
        $health = Get-DailyHealth $TargetTradeDate
      }
      if (-not $health.healthy) {
        throw "Daily bars are incomplete: $($health.detail | ConvertTo-Json -Compress)"
      }
      $tradeDate = [string]$health.detail.expected_trade_date
      $completionState = Get-RecoveryCompletionState $tradeDate
      if ($completionState.ready) {
        Write-Output (ConvertTo-Json -Compress -InputObject ([ordered]@{
          status = 'already_current'
          trade_date = $tradeDate
          completion = $completionState
        }))
        exit 0
      }
      $qmtHealth = Get-QmtHealth $tradeDate
      $qmtRequired = -not $qmtHealth.lifecycle.ready
      if ($qmtRequired -and -not (Test-TcpEndpoint -HostName $QmtHost -Port $QmtPort)) {
        throw "QMT API endpoint is unavailable: ${QmtHost}:$QmtPort"
      }
      $stResult = @('{"status":"manual_required","reason":"automatic_st_filter_disabled"}')
      if (-not $qmtHealth.lifecycle.ready) {
        $lifecycleExecution = Invoke-NativeCommand $QmtPython @((Join-Path $repositoryRoot 'scripts\sync_qmt_stock_lifecycle.py'), '--backend-container', $BackendContainer, '--qmt-host', $QmtHost, '--qmt-port', [string]$QmtPort)
        $lifecycleResult = @($lifecycleExecution.Output)
        if ($lifecycleExecution.ExitCode -ne 0) {
          $detail = @($lifecycleExecution.Output) + @($lifecycleExecution.ErrorOutput)
          throw "QMT lifecycle synchronization failed: $($detail -join [Environment]::NewLine)"
        }
      } else {
        $lifecycleResult = @('{"status":"skipped","reason":"already_current"}')
      }
      if (-not $qmtHealth.akshare.ready) {
        $akshareExecution = Invoke-NativeCommand $QmtPython @((Join-Path $repositoryRoot 'scripts\sync_akshare_stock_lifecycle.py'), '--backend-container', $BackendContainer)
        $akshareResult = @($akshareExecution.Output)
        if ($akshareExecution.ExitCode -ne 0) {
          $detail = @($akshareExecution.Output) + @($akshareExecution.ErrorOutput)
          throw "AKShare lifecycle synchronization failed: $($detail -join [Environment]::NewLine)"
        }
      } else {
        $akshareResult = @('{"status":"skipped","reason":"already_current"}')
      }
      $boardExecution = Invoke-NativeCommand 'docker' @('exec', '-e', 'PYTHONPATH=/app', '-w', '/app', $BackendContainer, '/app/.venv/bin/python', 'scripts/sync_stock_board_period.py')
      $boardResult = @($boardExecution.Output)
      if ($boardExecution.ExitCode -ne 0) {
        $detail = @($boardExecution.Output) + @($boardExecution.ErrorOutput)
        throw "Stock board-period synchronization failed: $($detail -join [Environment]::NewLine)"
      }
      if (-not $qmtHealth.factor.ready) {
        $factorResult = @(ConvertTo-Json -Compress -InputObject (Invoke-DerivedAdjustmentFactorSync $tradeDate))
      } elseif ($null -eq $factorResult) {
        $factorResult = @('{"status":"skipped","reason":"already_current"}')
      }
      $selection = Invoke-FormalSelection $tradeDate
      $smallCapSelection = Invoke-SmallCapMonthlySelection $tradeDate
      $netProfitGapSelection = Invoke-NetProfitGapDailySelection $tradeDate
      Write-Output (ConvertTo-Json -Compress -InputObject ([ordered]@{
        status = 'completed'
        trade_date = $tradeDate
        st_sync = Get-LastJsonLine $stResult
        lifecycle_sync = Get-LastJsonLine $lifecycleResult
        akshare_lifecycle_sync = Get-LastJsonLine $akshareResult
        board_period_sync = Get-LastJsonLine $boardResult
        factor_sync = Get-LastJsonLine $factorResult
        stock_selection = $selection
        small_cap_selection = $smallCapSelection
        net_profit_gap_selection = $netProfitGapSelection
      }))
      exit 0
    } catch {
      $failureMessage = "Recovery attempt $attempt/$MaxAttempts failed: $($_.Exception.ToString())"
      try {
        Add-Content -LiteralPath $failureLogPath -Value ("{0:o} {1}" -f (Get-Date), $failureMessage) -Encoding UTF8
      } catch {
        [Console]::Error.WriteLine("Unable to persist recovery failure log: $($_.Exception.Message)")
      }
      [Console]::Error.WriteLine($failureMessage)
      if ($attempt -lt $MaxAttempts) {
        Start-Sleep -Seconds $RetrySeconds
      }
    }
  }
  exit 1
} finally {
  if ($locationPushed) {
    Pop-Location -ErrorAction SilentlyContinue
  }
  if ($lockAcquired) {
    $mutex.ReleaseMutex()
  }
  if ($transcriptStarted) {
    Stop-Transcript | Out-Null
  }
  $mutex.Dispose()
}
