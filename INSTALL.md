# Installing Scanarr

The only thing you install yourself is **Docker**. A setup wizard does the rest: it asks for your folders, login and ports, checks every answer, then installs **Scanarr + qBittorrent + Prowlarr** already connected to each other, with a test at the end.

It works the same everywhere: a Windows laptop, a Mac, a Linux PC or a NAS. The wizard detects which one it's running on and fills that in for you (you can change it on its first page).

## 0. Install Docker (once)

Skip this if `docker version` already works on the machine, or if Docker is already installed on your NAS.

**Windows, Mac and Linux: the double-click setup (step 1) can do this for you.** It checks the computer first and, if Docker is missing, asks before installing it (one administrator prompt; on Windows a restart may be needed, then double-click again). The steps below are for doing it by hand, or if the automatic install doesn't work.

### Windows 10 / 11

You need 64-bit Windows 10 21H2 or newer (or Windows 11) and about 8 GB of RAM.

1. **Turn on virtualization.** Task Manager → Performance → CPU should show *Virtualization: Enabled*. If it says Disabled, switch on *Intel VT-x* or *AMD-V / SVM* in the BIOS/UEFI.
2. **Install WSL 2.** Open PowerShell **as administrator** and run:
   ```
   wsl --install --no-distribution
   ```
   Restart when it asks. (`wsl --update` brings an older WSL up to date.)
3. **Install Docker Desktop.** Download it from <https://www.docker.com/products/docker-desktop/>, run `Docker Desktop Installer.exe` and keep **Use WSL 2 instead of Hyper-V** ticked. Restart if asked.
4. **Start Docker Desktop** from the Start menu and accept the terms. Signing in to a Docker account is optional: you can skip it.
5. **Settings → General:** tick **Start Docker Desktop when you sign in to your computer**, so Scanarr comes back by itself after a reboot.
6. **Check it works.** In a new PowerShell window, `docker version` should list a *Server* section, and `docker run --rm hello-world` should print *Hello from Docker!*

> Keep the folders for Scanarr on a local drive (for example `C:\My Data\Docker`), not in OneDrive or on a network drive.

### Mac

You need one of the three newest macOS versions and at least 4 GB of RAM.

1. **Download Docker Desktop** from <https://www.docker.com/products/docker-desktop/>. Pick **Apple silicon** (M1 or newer) or **Intel chip**:  → About This Mac shows which one you have.
2. Open `Docker.dmg` and drag **Docker** into **Applications**.
3. **Start Docker** from Applications, approve the security prompts and accept the terms. Signing in is optional.
4. **Settings → General:** tick **Start Docker Desktop when you sign in to your computer**.
5. **Folders:** Docker can see everything under `/Users` (your home folder) and `/Volumes` (external drives) out of the box. Keep Scanarr's folders there, for example `/Users/<you>/Scanarr/...` or `/Volumes/<drive>/Media`. Anything else must be added under **Settings → Resources → File sharing**.
6. **Check it works.** In Terminal, `docker version` should list a *Server* section, and `docker run --rm hello-world` should print *Hello from Docker!*

> A Mac that goes to sleep pauses downloads. If it's going to download overnight, turn on System Settings → Battery/Energy → **Prevent automatic sleeping when the display is off** (while on power). Don't use a NAS share mounted in Finder as a Scanarr folder: Docker Desktop is slow and unreliable over SMB.

### UGREEN NAS (UGOS Pro)

Docker runs on the DXP models (for example the DXP2800 or DXP4800) and on the ARM-based DH4300 Plus; Scanarr's image works on both (Intel/AMD and ARM). The DH2300 has no Docker. Nothing is installed from the command line.

1. Sign in to the NAS web page (UGOS Pro) as an administrator.
2. **App Center** → search **Docker** → **Install**. If it asks where to keep Docker's data, choose the **SSD** volume, so containers don't keep the HDD awake.
3. Open the **Docker** app once and let it finish starting. Its **Project** page is where you'll paste Scanarr's setup file in step 1.
4. Note the NAS's IP address (Control Panel → Network) - you'll open the wizard at `http://<NAS-IP>:9700`.

> **Synology:** install **Container Manager** from Package Center; it has the same **Project → Create** page. **Other NAS:** any Docker app that can deploy a compose file (often called *Project*, *Stack* or *Compose*) works.

### Linux (Ubuntu, Debian, Fedora, ...)

```
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER      # then log out and back in, so you don't need sudo
sudo systemctl enable --now docker
docker run --rm hello-world
```

## 1. Start the setup wizard

Pick the one that matches your machine.

### Windows, Mac or Linux: double-click

Download the file for your computer from the **[latest release](https://github.com/mohammed-iris/scanarr/releases/latest)** and double-click it. It checks the computer (Windows/macOS version, memory, virtualization, WSL, Docker, internet, ports, free space), offers to install Docker if it's missing, makes sure Docker is running, asks for a parent folder (Config, Temp and Collection are created inside it), offers to remove an old install, downloads the newest Scanarr and **opens the wizard in your browser, already signed in**, with your folders filled in. No administrator rights needed.

| Computer | File | The first time |
|---|---|---|
| Windows | `Scanarr-Setup-Windows.bat` | If you see "Windows protected your PC": **More info → Run anyway**. |
| Mac | `Scanarr-Setup-Mac.zip`: unzip, then double-click `Scanarr Setup.command` | If macOS says it's from an unidentified developer: **right-click → Open → Open**. |
| Linux | `scanarr-setup.sh` | Run `bash scanarr-setup.sh` in a terminal (asks for `sudo` only if your user isn't in the `docker` group). |

Prefer one line in a terminal? It does exactly the same:

```
# Windows (PowerShell)
irm https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-windows.ps1 | iex

# Mac / Linux (Terminal)
bash -c "$(curl -fsSL https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-unix.sh)"
```

<details><summary>By hand, with plain Docker</summary>

```
docker run -d --name scanarr-setup -p 9700:9700 --user 0:0 -v /var/run/docker.sock:/var/run/docker.sock ghcr.io/mohammed-iris/scanarr setup
```

Then open the sign-in link from its log (below). On Linux add `sudo` if your user isn't in the `docker` group.
</details>

### NAS

**UGREEN NAS (or any NAS with a Docker web UI)**

1. Open **Docker → Project → Create**. Name it `scanarr-setup`.
2. Paste the contents of [`docker-compose.yml`](docker-compose.yml) from this repository and **Deploy**.

### Open the wizard: the sign-in link is in its log

The wizard can create and remove containers, so it's protected by a **secret link that's new every time it starts**. Opening the link signs you in; there's nothing to type. (The double-click setup and the one-line commands open it for you.)

Find it in the wizard's log, in the box that starts with *open this link to sign in*:

| Where the wizard runs | Where to see its log |
|---|---|
| UGREEN NAS | Docker app → **Container** → `scanarr-setup` → **Log** |
| Synology NAS | Container Manager → **Container** → `scanarr-setup` → **Log** |
| Windows or Mac (Docker Desktop) | Docker Desktop → **Containers** → `scanarr-setup` → **Logs** tab |
| Any terminal | `docker logs scanarr-setup` |

It looks like this:

```
  Scanarr setup wizard - open this link to sign in (new every time it starts):

    http://<this-machine>:9700/?key=Xk3v...

  SETUP KEY: Xk3v...
```

Replace `<this-machine>` with the machine's address: `localhost` on the same computer, or the NAS's IP such as `192.168.1.50`. Opened `http://<this-machine>:9700` without the link? The page asks for the **SETUP KEY**: copy it from the same box. The key changes every time the wizard starts, so always take the newest one.

Rather use a login you choose? Add `SETUP_USERNAME` and `SETUP_PASSWORD` (10+ characters) under `environment:` in the wizard's compose file, or `-e SETUP_USERNAME=... -e SETUP_PASSWORD=...` to the `docker run` command. The link keeps working too.

**The wizard never stays around:** it removes itself 2 minutes after a successful install (or right away with its button), and after 60 minutes without use if no install was finished. Scanarr keeps running; start the wizard again whenever you need it.

> If your NAS's Docker UI won't let a container use `/var/run/docker.sock`, the wizard still works: at the end it hands you one compose file to paste into **Project → Create** yourself.

## 2. Answer the wizard

Every field has a recommendation, and is checked before anything is installed.

| Step | What to enter | Tip |
|---|---|---|
| Device | Windows, Mac or NAS / Linux | Detected for you - change it only if it's wrong. NAS and Linux use the same kind of paths. |
| Folders | **Temp** (unfinished downloads), **Collection** (finished files), **Config** (app settings) | On the NAS: Temp and Config on the **SSD**, Collection on the **HDD**, so the HDD can sleep. On Windows: e.g. `C:\Scanarr\temp`. On a Mac: e.g. `/Users/<you>/Scanarr/temp`. Folders are created for you. |
| Login | One username and password for all three apps | Press **Generate** for a strong, readable password. |
| Ports | Scanarr's web page (**9797**) and the torrent port (random) | qBittorrent and Prowlarr get **no** ports of their own: you open them through Scanarr. |
| Indexers & subtitles | Where to search (YTS, The Pirate Bay, Knaben preselected), subtitle languages, optional TMDb / OpenSubtitles keys | Keys can be added later in Scanarr → Settings. |
| Extras | Time zone, phone notifications (ntfy), updates from inside Scanarr, Jellyfin, Tailscale (optionally with HTTPS), FlareSolverr | All optional. |

Press **Install**. The wizard downloads the apps, starts them and runs a test search. At the end you get a QR code to open Scanarr on your phone, and a button to remove the wizard.

## 3. Open Scanarr

`http://<that-machine>:9797`. The left bar has the three blocks, **Search**, **Downloads** and **Library**, with **Logs** and **Settings** at the bottom. Under **Settings → Apps** you'll find buttons that open qBittorrent and Prowlarr without another login, the version, update notices and the setup report.

**Your first download:** search, press **Download**, and watch it under Downloads. When it's done it appears in **Library → Unsorted** as *Pending*, with the name, folder and subtitles worked out. Check it (change anything you like) and press **Organize**. That's the *Ask me first* mode; Settings → Library → *Moving files into the Collection* switches to *Automatic* if you'd rather not approve each one.

**Install it as an app:** in Chrome or Edge, **Install app** in the status bar (or the install icon in the address bar) opens Scanarr in its own window, like a normal program. Browsers offer this on `localhost` and https (for example with Tailscale HTTPS).

For best download speed, forward the torrent port (shown under Apps) on your router to this machine. Scanarr tells you whether it's reachable.

## Later

- **Updates:** from inside Scanarr. Apps → **Update now** appears when a new version is out (if you allowed updates in the wizard, which is the default). Your settings are backed up first, and if the new version doesn't start, the old one comes back by itself.
- **Logs stay small:** each container keeps at most 3 × 10 MB of Docker logs, and Scanarr's own Log keeps a year (Settings → Safety & Cleanup, *Keep the Log*). Installs from before 1.3.2 get the Docker limit with their next update.
- **Most settings** (API keys, indexers, renaming, subtitles, schedule, login) are in Scanarr → Settings.
- **Files already in your Collection** (for example from before Scanarr): Library → Unsorted → **Check Collection** suggests better names, language folders and NSFW files to move out of Movies/TV. Or drop files into `Unsorted/` and press **Scan Unsorted**.
- **Move Temp or Collection to another folder or disk:** Scanarr → Settings → Library → **Your folders**. Type the new folder, press **Check**, then **Use these folders**: Scanarr restarts the apps with it in about a minute (needs *Allow updates from Scanarr*, on by default). Nothing to change in qBittorrent. Files already in the old folder stay there; move them yourself if you want them in the new one.
- **Move Config, change ports, repair, a fresh setup or uninstall:** start the wizard again (step 1). It finds your installation and offers those options. Uninstall never deletes your Collection folder.
- **Forgot the password:** it's printed at every start in the log of the `scanarr` container (Docker Desktop on Windows or Mac: Containers → scanarr → Logs; UGREEN: Docker → Container → scanarr → Log). You can also run the wizard → *Change settings* and set a new one.

## Where things are

```
Config/
  stack/compose.yml      the whole setup in one file (contains your login - keep it private)
  scanarr/               Scanarr's settings, history, library index, backups,
                         scanarr-memory.json (what Scanarr learned from your choices)
  qbittorrent/  prowlarr/
Temp/                    unfinished downloads only: Prowlarr/, QBit/ and YouTube/ (one folder per source)
Collection/
  Unsorted/              finished downloads + files you drop in; they wait in Library -> Unsorted for Organize
  Movies/<Language>/     clean names + subtitles + .nfo for Jellyfin
  TV/<Language>/
  Extras/<Studio>/       NSFW (no .nfo, keep it out of Jellyfin's libraries)
  YouTube/<channel>/  Music/<artist>/<album>/
  Audio/ Books/ Software/ Games/ Other/
  Recycle/               what you recycle in Library; empty it yourself
```

## Without the wizard

Scanarr also runs on its own next to a qBittorrent and Prowlarr you already have:
`docker run -d --name scanarr -p 9797:9797 -v /path/to/config:/config -v /path/to/completed:/path/to/completed ghcr.io/mohammed-iris/scanarr`
then fill in Settings → Prowlarr and qBittorrent. On Windows without Docker, double-click `run-windows.bat` (needs Python 3.11+).
