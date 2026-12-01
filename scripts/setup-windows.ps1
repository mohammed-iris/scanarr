# Scanarr setup for Windows (Docker Desktop).
#
# Run it in PowerShell with one line - nothing to download first:
#   irm https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-windows.ps1 | iex
#
# What it does:
#   0. checks this computer (Windows version, memory, virtualization, WSL, Docker, internet, ports) and
#      offers to install WSL 2 + Docker Desktop if they're missing (one admin prompt; may need a restart)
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

# --- Checks before anything is installed ------------------------------------------------------
$DockerExe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
$DockerBin = Join-Path $env:ProgramFiles "Docker\Docker\resources\bin"
if ((Test-Path $DockerBin) -and ($env:Path -notlike "*$DockerBin*")) { $env:Path += ";$DockerBin" }   # just installed: not on PATH yet

function Check($name, $ok, $detail, $level = "bad") {
    $mark = if ($ok) { "OK  " } elseif ($level -eq "warn") { "!   " } else { "X   " }
    $col = if ($ok) { "Green" } elseif ($level -eq "warn") { "Yellow" } else { "Red" }
    Say ("  {0}{1,-22} {2}" -f $mark, $name, $detail) $col
}
function DockerUp { docker info *> $null; return ($LASTEXITCODE -eq 0) }

Say "Checking this computer..." Cyan
$os = [Environment]::OSVersion.Version
$osOk = $os.Build -ge 19044
Check "Windows version" $osOk ("build $($os.Build)" + $(if (-not $osOk) { " - Docker Desktop needs Windows 10 21H2 (19044) or newer" } else { "" }))
$ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue).TotalPhysicalMemory / 1GB)
Check "Memory" ($ramGB -ge 8) "$ramGB GB" $(if ($ramGB -ge 4) { "warn" } else { "bad" })
$virt = $null
try { $virt = (Get-CimInstance Win32_Processor -ErrorAction Stop | Select-Object -First 1).VirtualizationFirmwareEnabled } catch { }
$hyper = $false
try { $hyper = [bool](Get-CimInstance Win32_ComputerSystem).HypervisorPresent } catch { }
Check "Virtualization" ($virt -or $hyper) $(if ($virt -or $hyper) { "on" } else { "off - turn on Intel VT-x / AMD-V (SVM) in the BIOS/UEFI" }) "warn"
wsl.exe --status *> $null
$wslOk = ($LASTEXITCODE -eq 0)
Check "WSL 2" $wslOk $(if ($wslOk) { "installed" } else { "not installed yet" }) "warn"
$haveDocker = [bool](Get-Command docker -ErrorAction SilentlyContinue) -or (Test-Path $DockerExe)
Check "Docker Desktop" $haveDocker $(if ($haveDocker) { "installed" } else { "not installed yet" }) "warn"
$net = $false
try { Invoke-WebRequest "https://ghcr.io/v2/" -UseBasicParsing -TimeoutSec 8 | Out-Null; $net = $true }
catch { if ($_.Exception.Response) { $net = $true } }      # 401 = reachable (it wants a login for the API itself)
Check "Internet / GitHub" $net $(if ($net) { "ghcr.io reachable" } else { "can't reach ghcr.io - check the internet connection or firewall" })
foreach ($port in @($WizardPort, 9797)) {
    $taken = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    Check "Port $port" (-not $taken) $(if ($taken) { "in use by another program" } else { "free" }) "warn"
}
if (-not $osOk) { Fail "This Windows version is too old for Docker Desktop. Update Windows and run this again." }
if (-not $net) { Fail "No connection to GitHub's image registry (ghcr.io). Check the internet connection and run this again." }

# --- Install Docker Desktop if it's missing ----------------------------------------------------
function Elevated($file, $argList) {
    # one Windows admin prompt (UAC) for this step only
    try { $p = Start-Process $file -ArgumentList $argList -Verb RunAs -Wait -PassThru -ErrorAction Stop; return $p.ExitCode }
    catch { Say "  (the administrator prompt was cancelled or failed: $($_.Exception.Message))" Yellow; return -1 }
}
$needRestart = $false
if (-not $haveDocker) {
    Say "`nDocker Desktop isn't installed. Scanarr needs it." Yellow
    Say "  - It's free for personal use and small businesses; larger companies need a paid Docker subscription." DarkGray
    Say "  - Installing needs administrator rights (one Windows prompt) and may need a restart." DarkGray
    $ans = Read-Host "Install WSL 2 and Docker Desktop now? (Y/n)"
    if ($ans -match '^(n|no)$') { Fail "OK - install Docker Desktop from https://www.docker.com/products/docker-desktop/ and run this again." }
    if (-not $wslOk) {
        Say "Installing WSL 2..." Cyan
        $code = Elevated "wsl.exe" "--install --no-distribution"
        if ($code -ne 0) { Say "WSL setup returned $code - Docker's installer will try again." Yellow }
        $needRestart = $true
    }
    Say "Installing Docker Desktop (a few minutes)..." Cyan
    $done = $false
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements
        $done = ($LASTEXITCODE -eq 0) -or (Test-Path $DockerExe)
    }
    if (-not $done) {
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
        $installer = Join-Path $env:TEMP "DockerDesktopInstaller.exe"
        Say "Downloading Docker Desktop from docker.com..." Cyan
        try { Invoke-WebRequest "https://desktop.docker.com/win/main/$arch/Docker%20Desktop%20Installer.exe" -OutFile $installer -UseBasicParsing }
        catch { Fail "Couldn't download Docker Desktop: $($_.Exception.Message)" }
        $code = Elevated $installer "install --quiet --accept-license --backend=wsl-2"
        Remove-Item $installer -ErrorAction SilentlyContinue
        $done = ($code -eq 0) -or (Test-Path $DockerExe)
    }
    if (-not $done) { Fail "Docker Desktop didn't install. Install it from https://www.docker.com/products/docker-desktop/ and run this again." }
    if ((Test-Path $DockerBin) -and ($env:Path -notlike "*$DockerBin*")) { $env:Path += ";$DockerBin" }
    Say "Docker Desktop installed." Green
    if ($needRestart) {
        Say "`nWindows needs a restart to finish setting up WSL 2." Yellow
        Say "Restart the computer, then double-click Scanarr Setup again - it continues from here." Yellow
        Read-Host "Press Enter to close"
        exit 0
    }
}

# --- Docker running? ---------------------------------------------------------------------------
if (-not (DockerUp)) {
    if (Test-Path $DockerExe) {
        Say "`nStarting Docker Desktop (the first start can take a few minutes; accept its terms if it asks)..." Cyan
        Start-Process $DockerExe
        for ($i = 0; $i -lt 90 -and -not (DockerUp); $i++) { Start-Sleep 2 }
    }
    if (-not (DockerUp)) { Fail "Docker Desktop isn't running yet. Wait until it says 'Engine running', then run this again. (Just installed it? Restart the computer first.)" }
}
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
try {
    $freeGB = [math]::Round((Get-PSDrive -Name $Parent.Substring(0, 1) -ErrorAction Stop).Free / 1GB)
    if ($freeGB -lt 20) { Say "`nOnly $freeGB GB free on $($Parent.Substring(0, 2)) - downloads need room. Consider another drive." Yellow }
} catch { }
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
$have = docker image inspect $Image *> $null; $have = ($LASTEXITCODE -eq 0)
Say $(if ($have) { "`nChecking for a newer Scanarr on GitHub..." } else { "`nDownloading Scanarr from GitHub (first time: a minute or two)..." }) Cyan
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
