param([switch]$DisposablePilot)

$ErrorActionPreference = 'Stop'
if (!$DisposablePilot -or !$IsWindows -or $env:GITHUB_ACTIONS -cne 'true' -or
    $env:RUNNER_ENVIRONMENT -cne 'github-hosted' -or $env:GITHUB_EVENT_NAME -cne 'pull_request' -or
    $env:RUNNER_OS -cne 'Windows' -or $env:RUNNER_ARCH -cne 'X64') {
    throw 'Requires explicit opt-in on a disposable GitHub-hosted Windows x64 PR runner'
}
$version = python -B -c 'from ai_usage_tracker.version import VERSION; print(VERSION)'
if ($LASTEXITCODE) { throw 'Cannot read source version' }
$output = Join-Path $env:RUNNER_TEMP 'NSIS build'
python -IB tools/packaging/nsis.py "v$version" $output | Out-Null
if ($LASTEXITCODE) { throw 'Installer build failed' }
$setup = Join-Path $output "ai-usage-tracker-v$version-windows-x64.exe"
if (!$env:DESKTOP_INVENTORY) { throw 'Missing desktop inventory' }
$root = Join-Path $env:LOCALAPPDATA 'Programs/AI Usage Tracker'
$link = Join-Path ([Environment]::GetFolderPath('Programs')) 'AI Usage Tracker.lnk'
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\blackbxdev.AIUsageTracker'
$remove = Join-Path $root 'Uninstall.exe'
$app = Join-Path $root 'AI Usage Tracker.exe'
$state = Join-Path $env:APPDATA 'ai-usage-tracker'
$keep = Join-Path $root '_internal/keep.txt'
foreach ($item in $root, $key, $link, $state) {
    if (Test-Path -LiteralPath $item) { throw 'Not a fresh profile' }
}
New-Item -ItemType Directory -Path $state | Out-Null
Set-Content "$state/config.json" '{"synthetic":true}'

function Check-Desktop([switch]$WithKeep) {
    $entry = Get-ItemProperty -LiteralPath $key
    if ($entry.DisplayVersion -ne $version -or $entry.UninstallString -ne "`"$remove`"" -or
        $entry.InstallLocation -ne $root -or !(Test-Path $remove) -or !(Test-Path $link)) { throw 'Bad registration' }
    $shell = New-Object -ComObject WScript.Shell
    if ($shell.CreateShortcut($link).TargetPath -ne $app) { throw 'Wrong shortcut target' }
    $options = @()
    if ($WithKeep) { $options += '--keep' }
    python -IB tools/packaging/installed.py $root "v$version" @options
    if ($LASTEXITCODE) { throw 'Installed validation failed' }
    if ((Get-FileHash -LiteralPath $remove).Hash -ne $entry.Uninstaller) { throw 'Bad uninstaller digest' }
}

function Invoke-Setup([string]$exe, [bool]$success) {
    $process = Start-Process -FilePath $exe -ArgumentList '/S' -Wait -PassThru
    $expected = if ($success) { 0 } else { 2 }
    if ($process.ExitCode -ne $expected) { throw "Unexpected setup exit $($process.ExitCode)" }
}

Invoke-Setup $setup $true
Check-Desktop
$uninstallerHash = (Get-FileHash -LiteralPath $remove).Hash
$pilot = @'
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from tools.packaging import windows_installed_launch
windows_installed_launch.launch(Path(sys.argv[1]), sys.argv[2], disposable=True)
'@
python -IB -c $pilot $root "v$version"
if ($LASTEXITCODE) { throw 'Installed Windows launch failed' }
Check-Desktop
if ((Get-FileHash -LiteralPath $remove).Hash -ne $uninstallerHash) { throw 'Uninstaller changed during launch' }
Write-Host 'WINDOWS_INSTALLED_PILOT_OK: responsive Welcome, WM_QUIT requested, exit 0, postcheck passed'
Invoke-Setup $remove $true
foreach ($item in $key, $link, $root) {
    if (Test-Path -LiteralPath $item) { throw 'Incomplete normal uninstall' }
}
Invoke-Setup $setup $true
Check-Desktop
Set-Content -LiteralPath $keep -NoNewline -Encoding ascii -Value 'unrelated'
$lock = [IO.File]::Open($app, 'Open', 'Read', 'None')
try { Invoke-Setup $setup $false } finally { $lock.Dispose() }
Check-Desktop -WithKeep
Invoke-Setup $setup $true
Check-Desktop -WithKeep
Remove-Item -LiteralPath $link
Invoke-Setup $setup $true
Check-Desktop -WithKeep
Remove-Item -LiteralPath $link
Invoke-Setup $remove $true
foreach ($item in $key, $link, $app, $remove) {
    if (Test-Path -LiteralPath $item) { throw 'Incomplete uninstall' }
}
if ((Get-ChildItem $root -File -Recurse -Force | Measure-Object).Count -ne 1 -or
    (Get-Content $keep) -ne 'unrelated' -or (Get-Content "$state/config.json") -ne '{"synthetic":true}') {
    throw 'Unexpected files after uninstall'
}
