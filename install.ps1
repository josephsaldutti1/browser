# Installs the built AgentBrowser app for the current user.
#   .\install.ps1 -Source <folder containing AgentBrowser.exe>
# App files go to %USERPROFILE%\AgentBrowser\app (settings/profile already live in
# %USERPROFILE%\AgentBrowser). Adds Desktop and Start Menu shortcuts.
# Uninstall: delete the two shortcuts and %USERPROFILE%\AgentBrowser\app
# (delete all of %USERPROFILE%\AgentBrowser to also remove settings and saved sign-ins).
param([Parameter(Mandatory = $true)][string]$Source)
$ErrorActionPreference = 'Stop'

$exe = Join-Path $Source 'AgentBrowser.exe'
if (-not (Test-Path $exe)) { throw "AgentBrowser.exe not found in $Source" }
if (Get-Process -Name AgentBrowser -ErrorAction SilentlyContinue) {
    throw 'AgentBrowser is running. Close its window, then run this again.'
}

$dest = Join-Path $env:USERPROFILE 'AgentBrowser\app'
if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
New-Item -ItemType Directory -Force $dest | Out-Null
Copy-Item -Recurse -Force (Join-Path $Source '*') $dest
$target = Join-Path $dest 'AgentBrowser.exe'

# Windows caches icons by file path, so give each icon version its own file name.
$srcIcon = Join-Path $dest '_internal\agentbrowser.ico'
if (-not (Test-Path $srcIcon)) { throw "agentbrowser.ico missing from the build ($srcIcon)" }
$hash = (Get-FileHash -Algorithm SHA256 $srcIcon).Hash.Substring(0, 10).ToLower()
$icon = Join-Path $dest "icon-$hash.ico"
Copy-Item $srcIcon $icon

$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
    $lnk = $shell.CreateShortcut((Join-Path $dir 'AgentBrowser.lnk'))
    $lnk.TargetPath = $target
    $lnk.WorkingDirectory = $dest
    $lnk.IconLocation = "$icon,0"
    $lnk.Description = 'AgentBrowser'
    $lnk.Save()
    Write-Output "Shortcut: $(Join-Path $dir 'AgentBrowser.lnk')"
}
Write-Output "Installed to $dest"
