# Double-click setup

Install Docker first ([step 0 in INSTALL.md](../INSTALL.md#0-install-docker-once)), then download the file for your computer from the [latest release](https://github.com/mohammed-iris/scanarr/releases/latest) and double-click it. It checks Docker, asks where to keep Scanarr's folders, starts the setup wizard and opens it in your browser, already signed in.

| Computer | File | First time |
|---|---|---|
| Windows | `Scanarr-Setup-Windows.bat` | If Windows shows "Windows protected your PC": **More info → Run anyway**. |
| Mac | `Scanarr-Setup-Mac.zip` (unzip, then double-click `Scanarr Setup.command`) | macOS may say it's from an unidentified developer: **right-click → Open → Open**. |
| Linux | `scanarr-setup.sh` | Run `bash scanarr-setup.sh` in a terminal. |

No administrator rights are needed (on Linux, `sudo` is asked for only if your user isn't in the `docker` group). Each file downloads the newest setup script from this repository, so an old download still installs the newest Scanarr.

What they run: [`scripts/setup-windows.ps1`](../scripts/setup-windows.ps1) and [`scripts/setup-unix.sh`](../scripts/setup-unix.sh). NAS: no launcher needed, see INSTALL.md.
