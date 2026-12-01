#!/usr/bin/env bash
# Scanarr setup for Mac - double-click this file.
# First time: macOS may say it's from an unidentified developer. Right-click it -> Open -> Open.
# It downloads the newest setup script from GitHub, so this file never needs updating.
cd "$HOME" || exit 1
bash -c "$(curl -fsSL https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-unix.sh)"
