#!/usr/bin/env bash
# Scanarr setup for Mac and Linux (Docker Desktop, OrbStack or Docker Engine).
#
# Double-click "Scanarr Setup.command" (Mac) / run scanarr-setup.sh (Linux), or paste this one line in a terminal:
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-unix.sh)"
#
# What it does:
#   1. checks Docker is running (on a Mac it starts Docker Desktop for you)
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

# --- Docker running? ---------------------------------------------------------------------------
command -v docker >/dev/null 2>&1 || fail "Docker isn't installed. See step 0 in https://github.com/mohammed-iris/scanarr/blob/main/INSTALL.md and run this again."
DOCKER="docker"
if ! docker info >/dev/null 2>&1; then
    if [ "$OS" = "Linux" ] && docker info 2>&1 | grep -qi "permission denied"; then
        say "${Y}Your user isn't in the 'docker' group, so this needs your password once (sudo).${N}"
        DOCKER="sudo docker"
        $DOCKER info >/dev/null 2>&1 || fail "Docker still isn't reachable. Check: sudo systemctl status docker"
    elif [ "$OS" = "Darwin" ]; then
        say "Starting Docker Desktop..."
        open -a Docker 2>/dev/null || open -a OrbStack 2>/dev/null || true
        for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
        docker info >/dev/null 2>&1 || fail "Docker Desktop isn't running. Start it, wait until it says 'Engine running', then run this again."
    else
        fail "Docker isn't running. Start it (sudo systemctl start docker) and run this again."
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
say "\n${C}Downloading the newest Scanarr from GitHub...${N}"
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
