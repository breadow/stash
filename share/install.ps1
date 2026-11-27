# Stash installer: sets up Python, ffmpeg and everything else Stash needs, then adds shortcuts.
# Safe to run again: it updates Stash and its parts and keeps your library and settings.
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$dest = if ($env:STASH_INSTALL_DIR) { $env:STASH_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\Stash' }

function Say($text) { Write-Host "  $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host ""; Write-Host "  $text" -ForegroundColor Red; Write-Host ""; exit 1 }
function Have($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User') + ";$env:LOCALAPPDATA\Microsoft\WinGet\Links"
}
function Get-WithWinget($id, $name) {
    if (-not (Have winget)) {
        Fail "Windows' package installer (winget) is missing. Install 'App Installer' from the Microsoft Store, then run this again."
    }
    Say "Installing $name (this can take a minute)..."
    winget install --id $id -e --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
    if ($LASTEXITCODE -ne 0) {  # some packages can only be installed for the whole PC
        winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
    }
    Refresh-Path
}
function Find-Python {
    # 3.10 to 3.13: the versions every part of Stash has ready-made downloads for
    if (Have py) {
        foreach ($v in '3.13', '3.12', '3.11', '3.10') {
            $p = & py "-$v" -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $p) { return ($p | Select-Object -First 1).Trim() }
        }
    }
    $found = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python31[0-3]\python.exe", "$env:ProgramFiles\Python31[0-3]\python.exe" -ErrorAction SilentlyContinue |
             Sort-Object FullName -Descending | Select-Object -First 1
    if ($found) { return $found.FullName }
    return $null
}

Write-Host ""
Write-Host "  Installing Stash" -ForegroundColor White
Write-Host ""
Refresh-Path

# 1. Python
$py = Find-Python
if (-not $py) {
    Get-WithWinget 'Python.Python.3.13' 'Python'
    $py = Find-Python
}
if (-not $py) { Fail "Couldn't install Python. Install Python 3.13 from python.org, then run this again." }
Say "Python: $py"

# 2. ffmpeg (playback analysis, effects, downloads) and Deno (YouTube downloads need it)
if (-not (Have ffmpeg)) { Get-WithWinget 'Gyan.FFmpeg' 'ffmpeg' }
if (-not (Have ffmpeg)) { Fail "Couldn't install ffmpeg. Run this again, or install it with:  winget install Gyan.FFmpeg" }
if (-not (Have deno)) { Get-WithWinget 'DenoLand.Deno' 'Deno' }
if (-not (Have deno)) { Say "Deno didn't install, so YouTube downloads may not work. Everything else will." }

# 3. Stash itself (stop a running copy first, so its files can be replaced)
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$dest\stash.pyw*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Say "Copying Stash to $dest"
New-Item -ItemType Directory -Force $dest | Out-Null
Copy-Item -Recurse -Force (Join-Path $here 'app\*') $dest
Get-ChildItem -Recurse $dest -File -ErrorAction SilentlyContinue | Where-Object { $_.FullName -notlike "*\.venv\*" } |
    Unblock-File -ErrorAction SilentlyContinue

# 4. Its own Python packages, kept apart from anything else on the PC
$venv = Join-Path $dest '.venv'
$vpy = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $vpy)) {
    Say "Setting up Stash's Python packages..."
    & $py -m venv $venv
    if (-not (Test-Path $vpy)) { Fail "Couldn't set up Python for Stash." }
}
& $vpy -m pip install --upgrade pip --quiet --disable-pip-version-check 2>$null | Out-Null
Say "Downloading PyQt, numpy, yt-dlp and friends..."
& $vpy -m pip install --upgrade --disable-pip-version-check --quiet -r (Join-Path $dest 'requirements.txt') | Out-Host
if ($LASTEXITCODE -ne 0) { Fail "Couldn't download Stash's Python packages. Check the internet connection and run this again." }

# 5. Shortcuts
$pythonw = Join-Path $venv 'Scripts\pythonw.exe'
if (-not $env:STASH_NO_SHORTCUTS) {
    $shell = New-Object -ComObject WScript.Shell
    $places = @([Environment]::GetFolderPath('Desktop'), (Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs'))
    foreach ($place in $places) {
        $s = $shell.CreateShortcut((Join-Path $place 'Stash.lnk'))
        $s.TargetPath = $pythonw
        $s.Arguments = '"' + (Join-Path $dest 'stash.pyw') + '"'
        $s.WorkingDirectory = $dest
        $s.IconLocation = Join-Path $dest 'stash.ico'
        $s.Description = 'Stash: your songs, videos and sounds'
        $s.Save()
    }
    Say "Added Stash to the Desktop and Start menu"
}

Write-Host ""
Write-Host "  Done! Stash is starting." -ForegroundColor Green
Write-Host "  Open it any time with Ctrl+Alt+Space, or from the Desktop / Start menu." -ForegroundColor Green
Write-Host ""
if (-not $env:STASH_NO_LAUNCH) {
    Start-Process -FilePath $pythonw -ArgumentList ('"' + (Join-Path $dest 'stash.pyw') + '"') -WorkingDirectory $dest
}
