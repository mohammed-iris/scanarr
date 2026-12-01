# Scanarr setup for Windows (Docker Desktop).
#
# Run it in PowerShell with one line - nothing to download first:
#   irm https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-windows.ps1 | iex
#
# What it does:
#   1. asks you for a parent folder (e.g. C:\My Data\Docker) and creates Config, Temp and Collection in it
#   2. optionally removes an old Scanarr install (containers only - your folders are never deleted)
#   3. pulls the newest Scanarr image from GitHub and starts the setup wizard with your folders filled in
#   4. opens the wizard in your browser (http://localhost:9700)

$ErrorActionPreference = "Continue"   # native docker commands are checked via $LASTEXITCODE
$Image = "ghcr.io/mohammed-iris/scanarr:latest"
$WizardPort = 9700

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }
function Fail($text) { Say "`n$text" Red; Read-Host "Press Enter to close"; exit 1 }

Say "`n=== Scanarr setup ===`n" Cyan

# --- Docker running? ---------------------------------------------------------------------------
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Fail "Docker isn't installed. Install Docker Desktop from https://www.docker.com/products/docker-desktop/ and run this again."
}
docker info *> $null
if ($LASTEXITCODE -ne 0) { Fail "Docker Desktop isn't running. Start it, wait until it says 'Engine running', then run this again." }
Say "Docker is running." Green

# --- Parent folder -----------------------------------------------------------------------------
$Parent = $null
try {
    Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    $dlg.Description = "Pick the parent folder for Scanarr. Config, Temp and Collection will be created inside it."
    $dlg.ShowNewFolderButton = $true
    $owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }
    if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) { $Parent = $dlg.SelectedPath }
    $owner.Dispose()
} catch {
    Say "(Folder picker not available - type the path instead.)" Yellow
}
if (-not $Parent) { $Parent = Read-Host "Parent folder (e.g. C:\My Data\Docker)" }
$Parent = $Parent.Trim().Trim('"').TrimEnd('\')
if ($Parent -notmatch '^[A-Za-z]:\\.+') { Fail "Use a full folder path inside a drive, e.g. C:\My Data\Docker (not a whole drive)." }

# finished downloads go to "Collection"; an older install's "Completed" folder is kept as it is
$Collection = Join-Path $Parent "Collection"
if ((Test-Path (Join-Path $Parent "Completed")) -and -not (Test-Path $Collection)) { $Collection = Join-Path $Parent "Completed" }
$Folders = [ordered]@{
    config    = Join-Path $Parent "Config"
    temp      = Join-Path $Parent "Temp"
    completed = $Collection
}
foreach ($f in $Folders.Values) { New-Item -ItemType Directory -Force -Path $f | Out-Null }
Say "`nFolders ready:" Green
$Folders.GetEnumerator() | ForEach-Object { Say ("  {0,-10} {1}" -f $_.Key, $_.Value) }

# --- Old install? ------------------------------------------------------------------------------
$old = @(docker ps -a --filter "name=scanarr" --format "{{.Names}}")
if ($old.Count -gt 0 -and $old[0]) {
    Say "`nFound an existing Scanarr install: $($old -join ', ')" Yellow
    $ans = Read-Host "Remove these containers and start fresh? Your folders and files are kept. (y/N)"
    if ($ans -match '^(y|yes)$') {
        $old | ForEach-Object { docker rm -f $_ | Out-Null }
        Say "Old containers removed." Green
    } else {
        docker rm -f scanarr-setup *> $null   # only the old wizard; the wizard will offer Update/Repair for the rest
    }
}

# --- Newest image ------------------------------------------------------------------------------
Say "`nDownloading the newest Scanarr from GitHub..." Cyan
docker pull $Image
if ($LASTEXITCODE -ne 0) { Fail "Couldn't download $Image. Check your internet connection." }
$ver = $null
try { $ver = (docker image inspect $Image | ConvertFrom-Json)[0].Config.Labels.'org.opencontainers.image.version' } catch { }
if ($ver) { Say "Scanarr version: $ver" Green }

# --- Start the wizard --------------------------------------------------------------------------
$busy = Get-NetTCPConnection -LocalPort $WizardPort -State Listen -ErrorAction SilentlyContinue
if ($busy) { Fail "Port $WizardPort is already in use by another program. Close it and run this again." }

docker run -d --name scanarr-setup --user 0:0 -p "${WizardPort}:9700" `
    -v /var/run/docker.sock:/var/run/docker.sock `
    -e "SCANARR_CONFIG=$($Folders.config)" `
    -e "SCANARR_TEMP=$($Folders.temp)" `
    -e "SCANARR_COMPLETED=$($Folders.completed)" `
    $Image setup | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "The setup wizard didn't start. See: docker logs scanarr-setup" }

Say "`nStarting the setup wizard..." Cyan
$url = "http://localhost:$WizardPort"
$up = $false
for ($i = 0; $i -lt 30; $i++) {
    try { Invoke-WebRequest "$url/api/ping" -UseBasicParsing -TimeoutSec 2 | Out-Null; $up = $true; break } catch { Start-Sleep 1 }
}
if (-not $up) { Fail "The wizard didn't answer at $url. See: docker logs scanarr-setup" }

# The wizard makes a new secret link every time it starts and prints it in its log: open it, nothing to type
$keyLine = (docker logs scanarr-setup 2>&1 | Select-String "SETUP KEY:" | Select-Object -Last 1)
$login = (docker logs scanarr-setup 2>&1 | Select-String "SETUP LOGIN" | Select-Object -Last 1)
if ($keyLine -and $keyLine.Line -match "SETUP KEY:\s*(\S+)") {
    $url = "$url/?key=$($Matches[1])"
    Say "`nOpening the wizard - the link signs you in (it's also in: docker logs scanarr-setup)." Cyan
} elseif ($login -and $login.Line -match "user:\s*(\S+)\s+password:\s*(\S+)") {
    # wizards before 1.3.2 used a user and password
    $wizUser, $wizPass = $Matches[1], $Matches[2]
    Say "`nSetup wizard login (asked by your browser):" Cyan
    Say "   user:     $wizUser" White
    Say "   password: $wizPass" White
    try { Set-Clipboard -Value $wizPass; Say "   (password copied to the clipboard)" DarkGray } catch {}
} else {
    Say "`nThe wizard's sign-in link is in its log: docker logs scanarr-setup" Yellow
}

Start-Process $url
Say "`nDone. The wizard is open in your browser - your folders are already filled in." Green
Say "Finish the steps there. Afterwards Scanarr is at http://localhost:9797`n"
