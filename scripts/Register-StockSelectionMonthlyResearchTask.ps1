[CmdletBinding()]
param(
  [string]$TaskName = 'XLQuant-StockSelection-Monthly-Research',
  [switch]$Remove
)

$ErrorActionPreference = 'Stop'
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$workerScript = Join-Path $PSScriptRoot 'Invoke-StockSelectionMonthlyResearch.ps1'
$powerShellExecutable = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

if ($Remove) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Output "Removed task: $TaskName"
  exit 0
}
if (-not (Test-Path -LiteralPath $workerScript)) {
  throw "Monthly research script was not found: $workerScript"
}

$escapedScript = $workerScript.Replace("'", "''")
$userName = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$startBoundary = (Get-Date -Day 1 -Hour 19 -Minute 30 -Second 0).ToString('s')
$taskXml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>XLQuant monthly Stage B research revalidation. It records evidence only and never changes production strategy parameters.</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$startBoundary</StartBoundary><Enabled>true</Enabled>
      <ScheduleByMonth><DaysOfMonth><Day>1</Day></DaysOfMonth><Months><January/><February/><March/><April/><May/><June/><July/><August/><September/><October/><November/><December/></Months></ScheduleByMonth>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="InteractiveUser"><UserId>$userName</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><StartWhenAvailable>true</StartWhenAvailable>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT8H</ExecutionTimeLimit><RestartOnFailure><Interval>PT30M</Interval><Count>2</Count></RestartOnFailure>
  </Settings>
  <Actions Context="InteractiveUser">
    <Exec><Command>$powerShellExecutable</Command><Arguments>-NoProfile -ExecutionPolicy Bypass -File &quot;$escapedScript&quot;</Arguments><WorkingDirectory>$repositoryRoot</WorkingDirectory></Exec>
  </Actions>
</Task>
"@

Register-ScheduledTask -TaskName $TaskName -Xml $taskXml -Force -ErrorAction Stop | Out-Null
Write-Output "Registered task: $TaskName"
