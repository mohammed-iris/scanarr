#!/usr/bin/env bash
# Scanarr setup for Linux. Run it with:  bash scanarr-setup.sh
# (or make it executable once: chmod +x scanarr-setup.sh, then double-click or ./scanarr-setup.sh)
# It downloads the newest setup script from GitHub, so this file never needs updating.
cd "$HOME" || exit 1
bash -c "$(curl -fsSL https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-unix.sh)"
