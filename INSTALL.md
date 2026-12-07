# Install

Scanarr is installed with a setup wizard that runs in Docker. The wizard installs Scanarr and qBittorrent, connects them, and runs a test. Torrent search uses Scanarr's qBittorrent search plugins (Knaben, The Pirate Bay, YTS).

**Requirements**

- Docker (Docker Desktop on Windows and macOS)
- Windows 10 21H2 or later, one of the three latest macOS versions, Linux, or a NAS with Docker
- 4 GB RAM (8 GB on Windows)

## 1. Install Docker

Skip this step if `docker version` already works. On Windows, macOS and Linux, the setup file in step 2 can install Docker for you.

### Windows

1. Confirm virtualization is enabled: Task Manager → Performance → CPU → *Virtualization: Enabled*. If it's disabled, enable Intel VT-x or AMD-V in the BIOS.
2. In PowerShell (as administrator), run:
   ```
   wsl --install --no-distribution
   ```
   Restart when prompted.
3. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) with **Use WSL 2** selected.
4. In Docker Desktop → Settings → General, select **Start Docker Desktop when you sign in**.
5. Verify: `docker run --rm hello-world`

Use folders on a local drive. OneDrive and network drives are not supported.

### macOS

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) for Apple silicon or Intel.
2. In Settings → General, select **Start Docker Desktop when you sign in**.
3. Verify: `docker run --rm hello-world`

Docker can access `/Users` and `/Volumes` by default. To use other locations, add them in Settings → Resources → File sharing. SMB shares mounted in Finder are not supported.

### UGREEN NAS

Supported on DXP models and the DH4300 Plus.

1. App Center → **Docker** → Install. Store Docker data on the SSD volume.
2. Open the Docker app once to complete setup.

On Synology, install **Container Manager**. On other NAS devices, use any Docker app that can deploy a compose file.

### Linux

```
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
sudo systemctl enable --now docker
```

Sign out and back in, then verify: `docker run --rm hello-world`

## 2. Start the setup wizard

### Windows, macOS, Linux

Download and run the file for your system from the [latest release](https://github.com/mohammed-iris/scanarr/releases/latest). The wizard opens in your browser, signed in.

| System | File | If blocked |
|---|---|---|
| Windows | `Scanarr-Setup-Windows.bat` | **More info → Run anyway** |
| macOS | `Scanarr-Setup-Mac.zip` → `Scanarr Setup.command` | Right-click → **Open** |
| Linux | `scanarr-setup.sh` | `bash scanarr-setup.sh` |

Or from a terminal:

```
# Windows (PowerShell)
irm https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-windows.ps1 | iex

# macOS / Linux
bash -c "$(curl -fsSL https://raw.githubusercontent.com/mohammed-iris/scanarr/main/scripts/setup-unix.sh)"
```

### NAS

1. Docker → **Project → Create**, name it `scanarr-setup`.
2. Paste [`docker-compose.yml`](docker-compose.yml) and deploy.
3. Open the sign-in link from the container log (below).

<details><summary>Plain Docker</summary>

```
docker run -d --name scanarr-setup -p 9700:9700 --user 0:0 -v /var/run/docker.sock:/var/run/docker.sock ghcr.io/mohammed-iris/scanarr setup
```
</details>

### Sign-in link

The wizard prints a one-time sign-in link and a **SETUP KEY** in its log each time it starts.

| Platform | Log location |
|---|---|
| UGREEN | Docker → Container → `scanarr-setup` → Log |
| Synology | Container Manager → Container → `scanarr-setup` → Log |
| Docker Desktop | Containers → `scanarr-setup` → Logs |
| Terminal | `docker logs scanarr-setup` |

Replace `<this-machine>` in the link with `localhost` or the NAS IP address. To set a fixed login instead, add `SETUP_USERNAME` and `SETUP_PASSWORD` (10+ characters) to the wizard's environment.

The wizard removes itself 2 minutes after a successful install, or after 60 minutes of inactivity.

## 3. Complete the wizard

| Step | Enter |
|---|---|
| Device | Windows, Mac or NAS / Linux (detected) |
| Folders | **Temp** and **Config** on the SSD, **Collection** on the HDD |
| Login | Username and password for Scanarr and qBittorrent |
| Ports | Scanarr web port (default 9797) and torrent port |
| Torrent sites & subtitles | Torrent sites, subtitle languages, optional TMDb and OpenSubtitles keys |
| Extras | Time zone, ntfy, in-app updates |

Select **Install**. When finished, the wizard shows a QR code for your phone.

## 4. Open Scanarr

Go to `http://<machine>:9797`.

For faster downloads, forward the torrent port (TCP and UDP) on your router. Settings → Apps shows whether it's reachable.

To install Scanarr as a desktop app, select **Install app** in the status bar (Chrome or Edge, on localhost or HTTPS).

## Maintenance

| Task | How |
|---|---|
| Update | Settings → Apps → **Update now**. Settings are backed up first; a failed update rolls back. |
| Move Temp or Collection | Settings → Library → **Your folders** |
| Move Config, change ports, repair, uninstall | Run the setup wizard again |
| Reset password | Shown in `docker logs scanarr` at startup, or set a new one in the wizard |
| Organize existing files | Library → Unsorted → **Check Collection**, or copy files into `Unsorted/` and select **Scan Unsorted** |

Uninstalling never deletes the Collection folder.

## File locations

```
Config/
  stack/compose.yml          full stack definition (contains your login)
  scanarr/                   settings, history, index, backups, scanarr-memory.json
  qbittorrent/
Temp/                        unfinished downloads
Collection/                  library (see README)
```

## Without the wizard

To use an existing qBittorrent (it needs Python for search plugins):

```
docker run -d --name scanarr -p 9797:9797 -v /path/to/config:/config -v /path/to/collection:/path/to/collection ghcr.io/mohammed-iris/scanarr
```

Then set the connections in Settings → Connections.
