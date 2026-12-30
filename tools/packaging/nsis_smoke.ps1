$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_EVENT_NAME -ne 'pull_request' -or !$IsWindows) {
    throw 'Requires a disposable Windows PR runner'
}
$version = python -B -c 'from ai_usage_tracker.version import VERSION; print(VERSION)'
if ($LASTEXITCODE) { throw 'Cannot read source version' }
$output = Join-Path $env:RUNNER_TEMP 'NSIS build'
python -IB tools/packaging/nsis.py "v$version" $output
if ($LASTEXITCODE) { throw 'Installer build failed' }
$setup = Join-Path $output "ai-usage-tracker-v$version-windows-x64.exe"
$source = Join-Path $output 'freeze/dist/AI Usage Tracker'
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

function Check-Desktop {
    $entry = Get-ItemProperty -LiteralPath $key
    if ($entry.DisplayVersion -ne $version -or $entry.UninstallString -ne "`"$remove`"" -or
        $entry.InstallLocation -ne $root -or !(Test-Path $remove) -or !(Test-Path $link)) { throw 'Bad registration' }
    $shell = New-Object -ComObject WScript.Shell
    if ($shell.CreateShortcut($link).TargetPath -ne $app) { throw 'Wrong shortcut target' }
    foreach ($file in Get-ChildItem -LiteralPath $source -File -Recurse -Force) {
        $relative = [IO.Path]::GetRelativePath($source, $file.FullName)
        $installed = Join-Path $root $relative
        if ((Get-FileHash -LiteralPath $installed).Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) {
            throw "Payload mismatch: $relative"
        }
    }
}

function Invoke-Setup([string]$exe, [bool]$success) {
    $process = Start-Process -FilePath $exe -ArgumentList '/S' -Wait -PassThru
    $expected = if ($success) { 0 } else { 2 }
    if ($process.ExitCode -ne $expected) { throw "Unexpected setup exit $($process.ExitCode)" }
}

Invoke-Setup $setup $true
Check-Desktop
Invoke-Setup $remove $true
foreach ($item in $key, $link, $root) {
    if (Test-Path -LiteralPath $item) { throw 'Incomplete normal uninstall' }
}
Invoke-Setup $setup $true
Check-Desktop
Set-Content $keep 'unrelated'
$lock = [IO.File]::Open($app, 'Open', 'Read', 'None')
try { Invoke-Setup $setup $false } finally { $lock.Dispose() }
Check-Desktop
Invoke-Setup $setup $true
Check-Desktop
Remove-Item -LiteralPath $link
Invoke-Setup $setup $true
Check-Desktop
Remove-Item -LiteralPath $link
Invoke-Setup $remove $true
foreach ($item in $key, $link, $app, $remove) {
    if (Test-Path -LiteralPath $item) { throw 'Incomplete uninstall' }
}
if ((Get-ChildItem $root -File -Recurse -Force | Measure-Object).Count -ne 1 -or
    (Get-Content $keep) -ne 'unrelated' -or (Get-Content "$state/config.json") -ne '{"synthetic":true}') {
    throw 'Unexpected files after uninstall'
}
