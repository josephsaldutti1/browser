# Run AgentBrowser straight from this source folder: no build, no install.
#   .\run-dev.ps1           start the app from source
#   .\run-dev.ps1 -Fresh    same, but wipe the dev profile first (signed out of everything)
#
# Differences from the installed app, so both can run side by side:
#   - settings/profile/log in %USERPROFILE%\AgentBrowser-dev (not ...\AgentBrowser)
#   - its own taskbar button ("AgentBrowser.Dev")
#   - the log also prints in this terminal
# The Python environment lives in %USERPROFILE%\AgentBrowser\dev-venv and is
# created (and refreshed when requirements.txt changes) automatically.
param([switch]$Fresh)
$ErrorActionPreference = 'Stop'

$src = $PSScriptRoot
$venv = Join-Path $env:USERPROFILE 'AgentBrowser\dev-venv'
$py = Join-Path $venv 'Scripts\python.exe'
$req = Join-Path $src 'requirements.txt'
$stamp = Join-Path $venv 'requirements.installed'

if (-not (Test-Path $py)) {
    Write-Output "Creating Python environment in $venv ..."
    & py -3 -m venv $venv
    if ($LASTEXITCODE -ne 0) { & python -m venv $venv }
    if (-not (Test-Path $py)) { throw "Could not create a Python environment at $venv" }
}
if (-not (Test-Path $stamp) -or (Get-Item $req).LastWriteTime -gt (Get-Item $stamp).LastWriteTime) {
    Write-Output 'Installing requirements ...'
    & $py -m pip install -q --disable-pip-version-check -r $req
    if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
    Copy-Item $req $stamp
}
& $py -m playwright install chromium
if ($LASTEXITCODE -ne 0) { throw 'Playwright Chromium install failed' }

$devHome = Join-Path $env:USERPROFILE 'AgentBrowser-dev'
if ($Fresh -and (Test-Path (Join-Path $devHome 'profile'))) {
    Remove-Item -Recurse -Force (Join-Path $devHome 'profile')
    Write-Output 'Dev profile wiped.'
}
# Reuse the installed app's settings (1Password account name) on first dev run.
$cfg = Join-Path $devHome 'config.json'
$mainCfg = Join-Path $env:USERPROFILE 'AgentBrowser\config.json'
if (-not (Test-Path $cfg) -and (Test-Path $mainCfg)) {
    New-Item -ItemType Directory -Force $devHome | Out-Null
    Copy-Item $mainCfg $cfg
}

$env:AGENTBROWSER_HOME = $devHome
$env:AGENTBROWSER_APP_ID = 'AgentBrowser.Dev'
$env:AGENTBROWSER_DEV = '1'
$env:PYTHONPATH = $src
Write-Output 'Starting AgentBrowser from source (close the window to stop) ...'
& $py -m agentbrowser.app
