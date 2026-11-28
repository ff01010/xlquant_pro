[CmdletBinding()]
param(
  [string]$BackendContainer = 'xlquant_pro-backend-1',
  [int]$BatchCount = 20
)

$ErrorActionPreference = 'Stop'
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$logDirectory = Join-Path $repositoryRoot 'var\log'
$mutex = [System.Threading.Mutex]::new($false, 'XLQuant-StockSelectionMonthlyResearch')
$lockAcquired = $false
$transcriptStarted = $false

try {
  $lockAcquired = $mutex.WaitOne(0)
  if (-not $lockAcquired) {
    Write-Output '{"状态":"跳过","原因":"已有研究任务正在执行"}'
    exit 0
  }
  if ($BatchCount -lt 1) {
    throw 'BatchCount 必须大于 0'
  }
  New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
  Start-Transcript -LiteralPath (Join-Path $logDirectory 'stock_selection_monthly_research.log') -Append | Out-Null
  $transcriptStarted = $true
  $errorPath = Join-Path $env:TEMP ("xlquant-monthly-research-" + [guid]::NewGuid().ToString() + '.log')
  $previousErrorActionPreference = $ErrorActionPreference
  try {
    # Python warnings are written to stderr. The Docker exit code, not a warning record,
    # is the authoritative success signal for this batch task.
    $ErrorActionPreference = 'Continue'
    $output = @(& docker exec -e 'PYTHONPATH=/app' -w /app $BackendContainer /app/.venv/bin/python `
      scripts/run_stock_selection_stage_b_revalidation.py --batch-count $BatchCount 2> $errorPath)
    $exitCode = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $previousErrorActionPreference
    $errorOutput = if (Test-Path -LiteralPath $errorPath) {
      @(Get-Content -LiteralPath $errorPath)
    } else {
      @()
    }
    Remove-Item -LiteralPath $errorPath -Force -ErrorAction SilentlyContinue
  }
  if ($exitCode -ne 0) {
    throw "阶段 B 月度再验证失败：$(@($output) + @($errorOutput) -join [Environment]::NewLine)"
  }
  $output | ForEach-Object { Write-Output $_ }
  $errorOutput | ForEach-Object { Write-Output "研究脚本提示：$_" }
} finally {
  if ($lockAcquired) {
    $mutex.ReleaseMutex()
  }
  if ($transcriptStarted) {
    Stop-Transcript | Out-Null
  }
  $mutex.Dispose()
}
