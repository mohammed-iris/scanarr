#!/usr/bin/env bash
# Scanarr setup for Mac and Linux (Docker Desktop, OrbStack or Docker Engine).
#
# Double-click "Scanarr Setup.command" (Mac) / run scanarr-setup.sh (Linux), or paste this one line in a terminal:
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-unix.sh)"
#
# What it does:
#   1. checks this computer (OS, memory, Docker, internet, ports), offers to install Docker if it's missing
#      (Mac: Docker Desktop via Homebrew or docker.com; Linux: get.docker.com) and starts it
#   2. asks for a parent folder (default ~/Scanarr) and creates Config, Temp and Collection in it
#   3. optionally removes an old Scanarr install (containers only - your folders are never deleted)
#   4. pulls the newest Scanarr image and starts the setup wizard with your folders filled in
#   5. opens the wizard in your browser, already signed in
set -u

IMAGE="ghcr.io/mohammed-iris/scanarr:latest"
PORT=9700
# Docker Desktop's CLI isn't always on the PATH of a double-clicked script
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:$HOME/.docker/bin:/Applications/Docker.app/Contents/Resources/bin:$HOME/.orbstack/bin"

if [ -t 1 ]; then C="\033[36m"; G="\033[32m"; Y="\033[33m"; R="\033[31m"; N="\033[0m"; else C=""; G=""; Y=""; R=""; N=""; fi
say()  { printf "%b\n" "$*"; }
# questions go straight to the terminal (stdout of ask() is the answer); no terminal = take the default
ask()  { local a=""; printf "%s" "$1" 2>/dev/null >/dev/tty; read -r a 2>/dev/null </dev/tty; printf "%s" "$a"; }
pause() { ask "$1" >/dev/null; }
fail() { say "\n${R}$*${N}"; pause "Press Enter to close "; exit 1; }

OS="$(uname -s)"
say "\n${C}=== Scanarr setup ===${N}\n"

# --- Checks before anything is installed ------------------------------------------------------
check() {   # check <ok 0/1> <name> <detail> [warn]
    if [ "$1" = 1 ]; then say "  ${G}OK${N}  $(printf '%-20s' "$2") $3"
    elif [ "${4:-}" = warn ]; then say "  ${Y}!${N}   $(printf '%-20s' "$2") $3"
    else say "  ${R}X${N}   $(printf '%-20s' "$2") $3"; fi
}
port_free() {
    ! { command -v lsof >/dev/null 2>&1 && lsof -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; } &&
    ! { command -v ss >/dev/null 2>&1 && ss -ltn 2>/dev/null | grep -q ":$1 "; }
}
say "${C}Checking this computer...${N}"
ARCH="$(uname -m)"
if [ "$OS" = "Darwin" ]; then
    MACV="$(sw_vers -productVersion 2>/dev/null || echo ?)"
    MAJOR="${MACV%%.*}"
    if [ "${MAJOR:-0}" -ge 13 ] 2>/dev/null; then check 1 "macOS" "$MACV ($ARCH)"; else check 0 "macOS" "$MACV - Docker Desktop supports the three newest macOS versions" warn; fi
    RAM=$(( $(sysctl -n hw.memsize 2>/dev/null || echo 0) / 1073741824 ))
else
    DISTRO="$(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-Linux}")"
    check 1 "Linux" "${DISTRO:-Linux} ($ARCH)"
    RAM=$(( $(awk '/MemTotal/ {print $2}' /proc/meminfo 2>/dev/null || echo 0) / 1048576 ))
fi
if [ "$RAM" -ge 4 ]; then check 1 "Memory" "$RAM GB"; else check 0 "Memory" "$RAM GB - 4 GB or more recommended" warn; fi
HAVE_DOCKER=0
command -v docker >/dev/null 2>&1 && HAVE_DOCKER=1
[ "$OS" = "Darwin" ] && { [ -d /Applications/Docker.app ] || [ -d /Applications/OrbStack.app ]; } && HAVE_DOCKER=1
if [ "$HAVE_DOCKER" = 1 ]; then check 1 "Docker" "installed"; else check 0 "Docker" "not installed yet" warn; fi
NET=0
code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 https://ghcr.io/v2/ 2>/dev/null || true)"
case "$code" in 2*|3*|401|403) NET=1 ;; esac     # 401 = reachable (it wants a login for the API itself)
if [ "$NET" = 1 ]; then check 1 "Internet / GitHub" "ghcr.io reachable"; else check 0 "Internet / GitHub" "can't reach ghcr.io - check the internet connection or firewall"; fi
for p in "$PORT" 9797; do
    if port_free "$p"; then check 1 "Port $p" "free"; else check 0 "Port $p" "in use by another program" warn; fi
done
[ "$NET" = 1 ] || fail "No connection to GitHub's image registry (ghcr.io). Check the internet connection and run this again."

# --- Install Docker if it's missing ------------------------------------------------------------
install_docker_mac() {
    say "  - Docker Desktop is free for personal use and small businesses; larger companies need a paid Docker subscription."
    say "  - Installing asks for your Mac password once."
    case "$(ask "Install Docker Desktop now? (Y/n) ")" in n|N|no|NO) fail "OK - install Docker Desktop from https://www.docker.com/products/docker-desktop/ and run this again." ;; esac
    if command -v brew >/dev/null 2>&1; then
        say "${C}Installing Docker Desktop with Homebrew...${N}"
        brew install --cask docker || fail "Homebrew couldn't install Docker Desktop."
    else
        local a="amd64"; [ "$ARCH" = "arm64" ] && a="arm64"
        local dmg; dmg="$(mktemp -d)/Docker.dmg"
        say "${C}Downloading Docker Desktop from docker.com (about 600 MB)...${N}"
        curl -fL --progress-bar -o "$dmg" "https://desktop.docker.com/mac/main/$a/Docker.dmg" || fail "Couldn't download Docker Desktop."
        say "${C}Installing (your Mac password)...${N}"
        sudo hdiutil attach -quiet -nobrowse -mountpoint /Volumes/Docker "$dmg" || fail "Couldn't open the Docker installer."
        sudo /Volumes/Docker/Docker.app/Contents/MacOS/install --accept-license --user="$(id -un)"; rc=$?
        sudo hdiutil detach -quiet /Volumes/Docker || true
        rm -f "$dmg"
        [ "$rc" = 0 ] || fail "Docker Desktop didn't install. Install it from https://www.docker.com/products/docker-desktop/ and run this again."
    fi
    say "${G}Docker Desktop installed.${N}"
}
install_docker_linux() {
    say "  - Installs Docker Engine with Docker's official script (get.docker.com). Asks for your password (sudo)."
    case "$(ask "Install Docker now? (Y/n) ")" in n|N|no|NO) fail "OK - install Docker (https://docs.docker.com/engine/install/) and run this again." ;; esac
    command -v curl >/dev/null 2>&1 || fail "curl is needed to install Docker. Install curl and run this again."
    curl -fsSL https://get.docker.com | sudo sh || fail "Docker's install script failed - see the messages above."
    sudo systemctl enable --now docker >/dev/null 2>&1 || sudo service docker start >/dev/null 2>&1 || true
    sudo usermod -aG docker "$(id -un)" 2>/dev/null && say "${Y}Added you to the 'docker' group - from your next login, no sudo is needed.${N}"
    say "${G}Docker installed.${N}"
}
if [ "$HAVE_DOCKER" = 0 ]; then
    say "\n${Y}Docker isn't installed. Scanarr needs it.${N}"
    { true </dev/tty; } 2>/dev/null || fail "Run this in a terminal to install Docker (it asks before installing anything)."
    if [ "$OS" = "Darwin" ]; then install_docker_mac; else install_docker_linux; fi
fi

# --- Docker running? ---------------------------------------------------------------------------
DOCKER="docker"
if ! docker info >/dev/null 2>&1; then
    if [ "$OS" = "Darwin" ]; then
        say "Starting Docker Desktop (the first start can take a few minutes; accept its terms if it asks)..."
        open -a Docker 2>/dev/null || open -a OrbStack 2>/dev/null || true
        for _ in $(seq 1 90); do docker info >/dev/null 2>&1 && break; sleep 2; done
        docker info >/dev/null 2>&1 || fail "Docker Desktop isn't running yet. Wait until it says 'Engine running', then run this again."
    else
        if docker info 2>&1 | grep -qi "permission denied"; then
            say "${Y}Using sudo for Docker this time (your user isn't in the 'docker' group yet).${N}"
            DOCKER="sudo docker"
        fi
        if ! $DOCKER info >/dev/null 2>&1; then
            say "Starting Docker..."
            sudo systemctl start docker >/dev/null 2>&1 || sudo service docker start >/dev/null 2>&1 || true
            sleep 2
        fi
        if ! $DOCKER info >/dev/null 2>&1 && [ "$DOCKER" = docker ] && sudo docker info >/dev/null 2>&1; then
            DOCKER="sudo docker"
        fi
        $DOCKER info >/dev/null 2>&1 || fail "Docker isn't reachable. Check: sudo systemctl status docker"
    fi
fi
say "${G}Docker is running.${N}"

# --- Parent folder -----------------------------------------------------------------------------
PARENT=""
if [ "$OS" = "Darwin" ]; then
    PARENT="$(osascript -e 'POSIX path of (choose folder with prompt "Pick the parent folder for Scanarr. Config, Temp and Collection will be created inside it.")' 2>/dev/null || true)"
elif command -v zenity >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    PARENT="$(zenity --file-selection --directory --title="Parent folder for Scanarr (Config, Temp and Collection go inside)" 2>/dev/null || true)"
fi
if [ -z "$PARENT" ]; then
    PARENT="$(ask "Parent folder [${HOME}/Scanarr]: ")"
    PARENT="${PARENT:-$HOME/Scanarr}"
fi
PARENT="${PARENT/#\~/$HOME}"
PARENT="${PARENT%/}"
case "$PARENT" in
    /*) ;;
    *) fail "Use a full folder path starting with /, e.g. $HOME/Scanarr" ;;
esac
if [ "$OS" = "Darwin" ]; then
    case "$PARENT" in
        /Users/*/*|/Volumes/*/*) ;;
        *) fail "On a Mac, pick a folder inside your home folder or a drive, e.g. $HOME/Scanarr or /Volumes/<drive>/Scanarr" ;;
    esac
fi
# finished downloads go to "Collection"; an older install's "Completed" folder is kept as it is
COLLECTION="$PARENT/Collection"
[ -d "$PARENT/Completed" ] && [ ! -d "$COLLECTION" ] && COLLECTION="$PARENT/Completed"
mkdir -p "$PARENT/Config" "$PARENT/Temp" "$COLLECTION" || fail "Couldn't create folders in $PARENT"
FREE_GB=$(( $(df -Pk "$PARENT" 2>/dev/null | awk 'NR==2 {print $4}' || echo 0) / 1048576 ))
[ "${FREE_GB:-0}" -lt 20 ] && say "\n${Y}Only ${FREE_GB} GB free where these folders are - downloads need room. Consider another drive.${N}"
say "\n${G}Folders ready:${N}"
say "  config     $PARENT/Config"
say "  temp       $PARENT/Temp"
say "  collection $COLLECTION"

# --- Old install? ------------------------------------------------------------------------------
OLD="$($DOCKER ps -a --filter "name=scanarr" --format "{{.Names}}" | tr '\n' ' ')"
if [ -n "${OLD// /}" ]; then
    say "\n${Y}Found an existing Scanarr install: ${OLD}${N}"
    case "$(ask "Remove these containers and start fresh? Your folders and files are kept. (y/N) ")" in
        y|Y|yes|YES) for c in $OLD; do $DOCKER rm -f "$c" >/dev/null; done; say "${G}Old containers removed.${N}" ;;
        *) $DOCKER rm -f scanarr-setup >/dev/null 2>&1 || true ;;   # only the old wizard; it offers Update/Repair for the rest
    esac
fi

# --- Newest image ------------------------------------------------------------------------------
if $DOCKER image inspect "$IMAGE" >/dev/null 2>&1; then say "\n${C}Checking for a newer Scanarr on GitHub...${N}"
else say "\n${C}Downloading Scanarr from GitHub (first time: a minute or two)...${N}"; fi
$DOCKER pull "$IMAGE" || fail "Couldn't download $IMAGE. Check your internet connection."
VER="$($DOCKER image inspect "$IMAGE" --format '{{ index .Config.Labels "org.opencontainers.image.version" }}' 2>/dev/null || true)"
[ -n "$VER" ] && [ "$VER" != "<no value>" ] && say "${G}Scanarr version: $VER${N}"

# --- Start the wizard --------------------------------------------------------------------------
if (command -v lsof >/dev/null 2>&1 && lsof -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1) ||
   (command -v ss >/dev/null 2>&1 && ss -ltn 2>/dev/null | grep -q ":$PORT "); then
    fail "Port $PORT is already in use by another program. Close it and run this again."
fi
$DOCKER run -d --name scanarr-setup --user 0:0 -p "$PORT:9700" \
    -v /var/run/docker.sock:/var/run/docker.sock \
    -e "SCANARR_CONFIG=$PARENT/Config" -e "SCANARR_TEMP=$PARENT/Temp" -e "SCANARR_COMPLETED=$COLLECTION" \
    "$IMAGE" setup >/dev/null || fail "The setup wizard didn't start. See: docker logs scanarr-setup"

say "\n${C}Starting the setup wizard...${N}"
URL="http://localhost:$PORT"
for _ in $(seq 1 30); do curl -fs "$URL/api/ping" >/dev/null 2>&1 && break; sleep 1; done
curl -fs "$URL/api/ping" >/dev/null 2>&1 || fail "The wizard didn't answer at $URL. See: docker logs scanarr-setup"

# The wizard makes a new secret link every time it starts and prints it in its log
KEY="$($DOCKER logs scanarr-setup 2>&1 | sed -n 's/.*SETUP KEY: *\([^ ]*\).*/\1/p' | tail -1)"
if [ -n "$KEY" ]; then
    URL="$URL/?key=$KEY"
    say "\n${C}Sign-in link (opens by itself; also in: docker logs scanarr-setup):${N}\n  $URL"
else
    say "\n${Y}The wizard's sign-in details are in its log: docker logs scanarr-setup${N}"
fi
if [ "$OS" = "Darwin" ]; then open "$URL"; else (xdg-open "$URL" >/dev/null 2>&1 &) ; fi

say "\n${G}Done. The wizard is open in your browser - your folders are already filled in.${N}"
say "Finish the steps there. Afterwards Scanarr is at http://localhost:9797\n"
pause "Press Enter to close this window "
