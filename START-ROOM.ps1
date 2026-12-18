# Optional launcher for a Windows participant with an existing dedicated Switchboard profile.
param([switch]$Check, [ValidatePattern('^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$')][string]$ResumeSession)
$ErrorActionPreference = 'Stop'
$profileHome = Split-Path -Parent $PSScriptRoot
$room = Join-Path $profileHome 'Room'
if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'bridge.json')) -or !(Test-Path -LiteralPath (Join-Path $profileHome 'config.toml')) -or !(Test-Path -LiteralPath $room)) {
    throw 'Run only the installed launcher from the ProjectStatus folder of the dedicated profile.'
}
$env:CODEX_HOME = $profileHome
$env:TMP = Join-Path $profileHome 'tmp'
$env:TEMP = $env:TMP
if (!(Test-Path -LiteralPath $env:TEMP)) {New-Item -Path $env:TEMP -ItemType Directory | Out-Null}
Set-Location -LiteralPath $room
$git=(Get-Command git.exe).Source
$bin=Join-Path (Split-Path (Split-Path $git)) 'bin'
if (Test-Path -LiteralPath (Join-Path $bin 'sh.exe')) { $env:PATH = "$env:PATH;$bin" }
$cli=(Get-Command codex.exe).Source
& $cli login status
if ($LASTEXITCODE -ne 0) { throw 'Dedicated profile is not signed in.' }
if ($Check) {
    & $cli mcp list
    exit $LASTEXITCODE
}
$agentArgs=@('--no-daemon','--sandbox','read-only','--ask-for-approval','on-request','--disable','shell_tool','--disable','unified_exec','--disable','computer_use','--disable','apps','--disable','multi_agent','--disable','multi_agent_v2')
if ($ResumeSession) {
    $found=@(Get-ChildItem -LiteralPath (Join-Path $profileHome 'sessions') -Filter "*-$ResumeSession.jsonl" -Recurse -File)
    if ($found.Count -ne 1) {throw 'Expected one existing room session.'}
    $agentArgs+=@('resume',$ResumeSession)
}
$mutex=[Threading.Mutex]::new($false,'Local\Switchboard-Codex-Participant')
try {
    try { $acquired=$mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $acquired=$true }
    if (!$acquired) {throw 'The room terminal is already running.'}
    $prompt=[IO.File]::ReadAllText((Join-Path $PSScriptRoot 'START.txt')).Trim()
    & $cli @agentArgs $prompt
    $status=$LASTEXITCODE
} finally {
    if ($acquired) {$mutex.ReleaseMutex()}
    $mutex.Dispose()
}
exit $status
