# Let Claude drive the browser to do a task.
#   .\run-agent.ps1                         opens the app: type requests in its window
#   .\run-agent.ps1 -Remote                 phone remote: open the printed link on your iPhone
#   .\run-agent.ps1 "Sign in to amazon.com and open my orders"
#   .\run-agent.ps1 -Headless "..."         no browser window
#   .\run-agent.ps1 -Start https://www.amazon.com "..."
#   .\run-agent.ps1 -Model glm-5.3 -Effort medium "..."
# Needs HF_TOKEN for Hugging Face models, ANTHROPIC_API_KEY for Claude (see README). 1Password uses the account in
# %USERPROFILE%\AgentBrowser\config.json. Approvals (autofill, risky clicks,
# questions from Claude) are asked in this terminal.
param(
    [Parameter(Position = 0)][string]$Task,
    [switch]$Headless,
    [switch]$Remote,
    [int]$Port = 8765,
    [string]$Start,
    [string]$Effort = 'medium',
    [ValidateSet('deepseek-v4.1-flash', 'glm-5.3-flash', 'glm-5.3', 'qwen4-35b', 'sonnet', 'opus', 'haiku')]
    [string]$Model = 'deepseek-v4.1-flash'
)
$ErrorActionPreference = 'Stop'
$src = $PSScriptRoot
$venv = Join-Path $env:USERPROFILE 'AgentBrowser\dev-venv'
$py = Join-Path $venv 'Scripts\python.exe'
$req = Join-Path $src 'requirements.txt'
$stamp = Join-Path $venv 'requirements.installed'

if (-not (Test-Path $py)) { throw "Python environment missing: run .\run-dev.ps1 once first." }
if (-not (Test-Path $stamp) -or (Get-Item $req).LastWriteTime -gt (Get-Item $stamp).LastWriteTime) {
    Write-Output 'Installing requirements ...'
    & $py -m pip install -q --disable-pip-version-check -r $req
    if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
    Copy-Item $req $stamp
}
& $py -m playwright install chromium
if ($LASTEXITCODE -ne 0) { throw 'Playwright Chromium install failed' }

# Use the saved keys, so a stale value left in this terminal can't override a newer one.
foreach ($name in 'ANTHROPIC_API_KEY', 'HF_TOKEN') {
    $saved = [Environment]::GetEnvironmentVariable($name, 'User')
    if ($saved) { [Environment]::SetEnvironmentVariable($name, $saved, 'Process') }
}

$env:PYTHONPATH = $src
if ($Remote) {
    & $py -m agentbrowser.remote --port $Port
    exit $LASTEXITCODE
}
if (-not $Task) {
    # The app has its own model/effort pickers (defaults: sonnet, medium).
    & $py -m agentbrowser.agent_app
    exit $LASTEXITCODE
}
$agentArgs = @('-m', 'agentbrowser.agent', $Task, '--effort', $Effort, '--model', $Model)
if ($Headless) { $agentArgs += '--headless' }
if ($Start) { $agentArgs += @('--start', $Start) }
$env:PYTHONPATH = $src
& $py @agentArgs
