# Troubleshooting

If your issue isn't listed, [open an issue](https://github.com/mohammed-iris/scanarr/issues/new/choose) with your Scanarr version, device and [log](#logs).

- [Installation](#installation)
- [Sign-in](#sign-in)
- [Downloads](#downloads)
- [Library](#library)
- [Search](#search)
- [YouTube](#youtube)
- [Subtitles](#subtitles)
- [Updates](#updates)
- [Logs](#logs)

## Installation

**"Cannot connect to the Docker daemon"**
Docker isn't running. Start Docker Desktop and wait for *Engine running*, then verify with `docker run --rm hello-world`.

**Windows: WSL or virtualization missing**
Run `wsl --install --no-distribution` as administrator and restart. If the error persists, enable Intel VT-x or AMD-V in the BIOS.

**macOS: folder not accessible**
Add the folder in Docker Desktop → Settings → Resources → File sharing, or use a folder under `/Users` or `/Volumes`.

**"That location doesn't exist on this machine"**
The drive or volume in the path isn't available. Check the volume number in Storage Manager (`/volume1`, `/volume2`), or connect the external drive.

**"Port 9797 is already in use"**
Choose another port in the wizard's Ports step.

**NAS Docker app doesn't allow `/var/run/docker.sock`**
Continue the wizard. It generates a compose file to deploy in Docker → Project → Create.

## Sign-in

**Wizard sign-in**
Use the link or **SETUP KEY** from the `scanarr-setup` log. A new key is generated each time the wizard starts.

**Forgotten Scanarr password**
The login is shown in the `scanarr` log at startup. To change it, run the wizard → *Change settings / repair*.

## Downloads

**A download finished but wasn't moved**
*Ask me first* is enabled (default). Open Library → Unsorted and select **Organize**. Items with an amber note need a title, year or type first.

**Slow downloads, or "Not reachable from outside"**
Forward the torrent port (TCP and UDP) shown in Settings → Apps on your router.

**Download marked as dead**
No progress for 6 hours (Settings → Automation). Choose a result with more seeders.

**"Blocked as a fake release"**
The movie or TV torrent contained a program file. Choose a different result.

**Downloads paused automatically**
Free space in Temp or Collection is below the disk-full guard (default 10 GB). Free up space; downloads resume automatically.

**"Folder missing – downloads paused"**
The disk wasn't mounted when Docker started. Reconnect the disk; Scanarr resumes within a few minutes. If you replaced the disk intentionally, select **This is the right folder** in Library → Collection. Don't delete `.scanarr-folder`.

**"Restored from the backup"**
A settings or history file was damaged. Scanarr renamed it to `*.damaged-…` and restored the latest backup. Downloaded files are not affected.

**Files added to Unsorted don't appear**
Windows, macOS and network folders don't report new files. Select **Scan Unsorted** in Library → Unsorted.

## Library

**A film was matched wrongly, or not at all**
Add a TMDb key (Settings → Library) for the best results. In Unsorted, correct the title or use **Wrong match?**; Scanarr applies your correction to similar names later. Sources can be turned on or off in Settings → Library → *Name lookup*.

**Movie in the wrong language folder**
Folders use the original language from TMDb. Change the language in Library → Unsorted before organizing, or use **Move to** in Library → Collection.

**Files added directly to Movies or TV aren't processed**
Scanarr doesn't scan Movies or TV. Copy files into `Unsorted/` and select **Scan Unsorted**, or select **Check Collection**.

**Adult release in Movies or TV**
Select **Check Collection** in Library → Unsorted, then organize the *NSFW in Movies* items. To correct one manually, set its type to **NSFW**; the studio is remembered.

**Where did a sent-back or undone file go?**
Send back and Undo move movies and episodes to `Collection/Unsorted` with status *Returned*. Other undone renames return to their original location.

**Recycle folder is large**
Items are never deleted. Empty `Collection/Recycle` manually.

**Memory file location**
`scanarr-memory.json` in the Config folder. The path is shown in Settings → System → Backup. Deleting it is safe.

**"The updater is from an older Scanarr"**
Run the wizard and choose *Repair*.

## Search

**No results or indexer errors**
Settings → Torrent search → Indexer health → **Test all** runs a real search on each site. If a search plugin fails, Apps → **Update search plugins** fetches the newest versions (Scanarr also does this every day); a site may also be down or blocked where you are.

**Torrent tab returns nothing**
Settings → qBittorrent search plugins: select **Install Scanarr's plugins**, and check that at least one plugin is enabled.

**Prowlarr is gone after updating to 1.9**
Scanarr no longer uses Prowlarr, FlareSolverr, Jellyfin or Tailscale; the update removed their containers. Their settings folders in `Config/` are kept until you delete them. External qBittorrent installs need Python for plugins.

## YouTube

**"Sign in to confirm you're not a bot"**
Scanarr retries with increasing delays. If it continues, increase the pause in Settings → Library → YouTube, or add a `cookies.txt` from a spare account.

**Downloads fail after a YouTube change**
Settings → Library → YouTube → **Update now**.

**Movie title is empty in Unsorted**
The title couldn't be read from the video name. Enter the title and year, then organize.

## Subtitles

**No subtitles downloaded**
Add your OpenSubtitles key and account in Settings → Library → Subtitles. Missing subtitles are retried daily for 7 days. Replace a subtitle in Logs → History → Subs.

## Updates

**"Update now" not shown**
In-app updates were disabled in the wizard. Run the wizard and choose *Update to the latest version*.

**Update failed**
The previous version is restored automatically. Check the log and report the error.

## Logs

| Platform | Location |
|---|---|
| Docker Desktop | Containers → `scanarr` → Logs |
| UGREEN | Docker → Container → `scanarr` → Log |
| Synology | Container Manager → Container → `scanarr` → Log |
| Terminal | `docker logs scanarr` |

Remove passwords from logs before sharing. The `SETUP LOGIN` and web login lines contain passwords.
