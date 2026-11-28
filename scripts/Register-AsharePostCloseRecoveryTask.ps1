[CmdletBinding()]
param(
  [string]$TaskName = 'XLQuant-Ashare-PostClose-Recovery',
  [string]$QmtPython = 'C:\Users\zhongying\AppData\Local\Programs\Python\Python310\python.exe',
  [string]$QmtHost = '127.0.0.1',
  [ValidateRange(1, 65535)]
  [int]$QmtPort = 58611,
  [switch]$Remove
)

$ErrorActionPreference = 'Stop'
$repositoryRoot = Split-Path -Parent $PSScriptRoot
$workerScript = Join-Path $PSScriptRoot 'Invoke-AsharePostCloseRecovery.ps1'
$powerShellExecutable = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

if ($Remove) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Output "Removed task: $TaskName"
  exit 0
}
if (-not (Test-Path -LiteralPath $workerScript)) {
  throw "Recovery script was not found: $workerScript"
}
if (-not (Test-Path -LiteralPath $QmtPython)) {
  throw "QMT Python was not found: $QmtPython"
}

$escapedScript = $workerScript.Replace("'", "''")
$escapedPython = $QmtPython.Replace("'", "''")
$escapedQmtHost = $QmtHost.Replace("'", "''")
$userName = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$startBoundary = (Get-Date -Hour 15 -Minute 55 -Second 0).ToString('s')
$taskXml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>XLQuant post-close recovery for daily bars, QMT ST, adjustment factors, and stock selection.</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$startBoundary</StartBoundary><Enabled>true</Enabled>
      <Repetition><Interval>PT15M</Interval><Duration>PT8H</Duration><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
    <BootTrigger>
      <Enabled>true</Enabled><Delay>PT1M</Delay>
      <Repetition><Interval>PT15M</Interval><Duration>PT2H</Duration><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
    </BootTrigger>
  </Triggers>
  <Principals>
    <Principal id="InteractiveUser"><UserId>$userName</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><StartWhenAvailable>true</StartWhenAvailable>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit><RestartOnFailure><Interval>PT5M</Interval><Count>12</Count></RestartOnFailure>
  </Settings>
  <Actions Context="InteractiveUser">
    <Exec><Command>$powerShellExecutable</Command><Arguments>-NoProfile -ExecutionPolicy Bypass -File &quot;$escapedScript&quot; -QmtPython &quot;$escapedPython&quot; -QmtHost &quot;$escapedQmtHost&quot; -QmtPort $QmtPort</Arguments><WorkingDirectory>$repositoryRoot</WorkingDirectory></Exec>
  </Actions>
</Task>
"@

Register-ScheduledTask -TaskName $TaskName -Xml $taskXml -Force -ErrorAction Stop | Out-Null
Write-Output "Registered task: $TaskName"
