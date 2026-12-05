# Troubleshooting

Short answers to the problems people run into most. If yours isn't here, [open an issue](https://github.com/mohammed-iris/scanarr/issues/new/choose) and include your Scanarr version, your device and the log (see [Getting the log](#getting-the-log)).

- [Installing](#installing)
- [Logging in](#logging-in)
- [Downloads and renaming](#downloads-and-renaming)
- [Searching](#searching)
- [Subtitles](#subtitles)
- [Updates](#updates)
- [Getting the log](#getting-the-log)

## Installing

**`docker` isn't recognised, or "Cannot connect to the Docker daemon"**
Docker isn't installed or isn't running. Follow [step 0 in INSTALL.md](../INSTALL.md#0-install-docker-once), then start Docker Desktop (Windows / Mac) and wait until it says *Engine running*. `docker run --rm hello-world` must work before the wizard can.

**Windows: Docker Desktop says WSL or virtualization is missing**
Open PowerShell as administrator, run `wsl --install --no-distribution` (or `wsl --update`) and restart. If it still fails, turn on *Intel VT-x* or *AMD-V / SVM* in the BIOS/UEFI; Task Manager → Performance → CPU shows *Virtualization: Enabled* when it's on.

**The wizard picked the wrong device**
Change it on the wizard's first page (**This device**: Windows, Mac, NAS / Linux). The folder suggestions change with it.

**Mac: "Docker Desktop can't see this folder"**
Docker Desktop only shares `/Users` and `/Volumes` by default. Keep Scanarr's folders under your home folder or on a drive, or add the folder in Docker Desktop → Settings → Resources → **File sharing**.

**"That location doesn't exist on this machine"**
The drive or volume in the path isn't there. On a NAS check the volume number in Storage Manager (`/volume1`, `/volume2` ...). On a Mac, an external drive must be plugged in and is `/Volumes/<its name>`. The wizard never creates a missing drive on purpose, so a typo can't fill up the system disk.

**"Port 9797 is already in use"**
Another app uses that port. Pick a different one in the wizard's Ports step (any number from 1024 to 65535), then open Scanarr at `http://<machine>:<that port>`.

**The NAS's Docker app won't give the wizard `/var/run/docker.sock`**
The wizard still works: at the end it hands you one compose file. Paste it into Docker → **Project → Create** yourself.

## Logging in

**Wizard login**
A new user and password are made every time the wizard starts. They're in its log: look for `SETUP LOGIN` (see [Getting the log](#getting-the-log), container `scanarr-setup`).

**Forgot Scanarr's password**
It's printed in the log of the `scanarr` container at every start. Or start the wizard again → *Change settings / repair* and set a new one.

## Downloads and renaming

**Where's Incoming?**
Since 1.5, finished movie and TV downloads land in **`Collection/Unsorted`** and are sorted from there, the same as files you drop in yourself. Anything left in `Incoming` is moved to Unsorted automatically, and the empty `Incoming` folder is removed.

**A movie is in the wrong language folder**
The folder is the film's **original** language from TMDb (a Hindi dub of an English film goes to `English`). Without a TMDb key, Scanarr uses a language named in the release, if any. Before organizing, change the language in **Library → Unsorted**. Already filed? Select it in **Library → Collection** and **Move to** the right folder, or turn **Language folders** off in Settings → Library.

**A download finished but nothing moved**
That's *Ask me first* (the default): it waits in **Library → Unsorted** as Pending. Check it and press **Organize**. Items with a short amber note need something from you first (a title, a year, or a different type). Prefer hands-off? Settings → Library → *Moving files into the Collection* → **Automatic**. Adding a free TMDb key (Settings → Connections) makes matching much better.

**I pressed Undo or Send back: where did the file go?**
**↩ Send back to Unsorted** (Library → Collection) moves it to **`Collection/Unsorted`**, where it waits in Library → Unsorted as *Returned*: change it and Organize again. **Undo** in Logs → History gives a movie or episode its original name back and does the same. Undo of anything else (a fixed library file, a tidied Extras name) puts it back exactly where it was.

**I copied a file into Movies/ or TV/ and nothing happened**
Movies and TV are your finished library, and Scanarr never scans them by itself (so the HDD can sleep). Either drop the file into **Unsorted** and press **Scan Unsorted** (Library → Unsorted), or press **Check Collection** there: it suggests fixes for files already in Movies and TV, shown as *Fix* to tick and Organize.

**Settings → Your folders says "The updater is from an older Scanarr"**
Updaters before 1.4.1 don't update themselves. Run once in a terminal: `docker compose -p scanarr -f "<your Config folder>/stack/compose.yml" up -d updater` (on Windows e.g. `"C:\My Data\Docker\Config\stack\compose.yml"`), or start the setup wizard and choose Repair. From 1.4.1 on, the updater keeps itself up to date.

**Files dropped into Unsorted aren't picked up**
On Windows, Mac and network folders Docker doesn't pass on file-change events, so Scanarr notices Unsorted when a download finishes, at the daily housekeeping time, or when you press **Scan Unsorted** (Library → Unsorted). On a NAS with local disks it notices right away.

**Downloads are slow, or the status bar says "Not reachable from outside"**
Forward the torrent port shown under Settings → Apps (TCP and UDP) on your router to the machine running Scanarr. Downloads still work without it, just slower.

**A download is marked "dead"**
It made no progress for the time set in Settings (default 6 hours), usually because nobody is sharing it. Pick another result with more seeds.

**A download was "blocked as a fake release"**
The movie/TV torrent contained a program (`.exe`, `.scr`, ...), a classic malware trick. Scanarr removed it. Pick a different result.

**Downloads paused by themselves**
Temp or Collection dropped below the free space set in Settings (*disk guard*, default 10 GB). Free up space and they resume automatically.

**"Folder missing - downloads paused"**
Scanarr keeps a small hidden file called `.scanarr-folder` in Collection and Temp. If it's gone, the folder Scanarr sees isn't your real one. This usually means the disk wasn't connected or mounted when Docker started, so Docker created an empty folder in its place. Downloads are paused and nothing is moved, so your system drive doesn't fill up.
- **The disk is back:** Scanarr notices within a few minutes and carries on. You can also restart the containers (Settings → Apps → Restart, or `docker compose -p scanarr restart`).
- **You replaced the disk on purpose:** in **Library → Collection**, press **This is the right folder**.
- Don't delete `.scanarr-folder`.

**Settings or history "restored from the backup"**
A power cut can damage a file while it's being saved. When Scanarr starts, it checks its settings and history database. If one of them is damaged, Scanarr keeps it under a new name (`*.damaged-…`) and puts back the newest automatic backup from `<Config>/backups`. Your downloaded files are never affected.

## Searching

**No results, or an indexer shows an error**
Open Apps → **Open Prowlarr** and test the indexer there. Some sites block certain countries or networks. Sites behind Cloudflare need **FlareSolverr** (turn it on in the wizard). Searches give up on an indexer after 15 seconds so one slow site doesn't hold up the rest (Settings → Prowlarr).

## QBit search (qBittorrent's plugins)

**The QBit tab finds nothing, or says search isn't available**
- Settings → qBittorrent search plugins must list at least one plugin that's switched on. Install one by pasting its address (ending in `.py`).
- qBittorrent runs plugins with Python. The qBittorrent container in Scanarr's stack has it. If you use your own qBittorrent without Python, its search won't work.
- Some plugin sites are slow: QBit waits up to the indexer time limit (Settings → Connections), then shows what it has.

**"Prowlarr unreachable: showing QBit plugin results"**
Prowlarr didn't answer, or every indexer failed, so Scanarr searched with the plugins instead. Check Apps (is Prowlarr running?) and Settings → Indexer health. To turn this off, set Settings → qBittorrent search plugins → **Only in the QBit tab**.

## YouTube

**"YouTube wants a sign-in to prove this isn't a bot"**
YouTube does this when one address downloads a lot, and always for servers in data centres. Scanarr waits an hour and tries again, then two hours, and so on. If it keeps happening:
- lower the pace in Settings → YouTube (longer pause, a speed limit)
- or add a `cookies.txt` there: sign in to YouTube in your browser (a spare account is best), export the cookies for youtube.com with a "cookies.txt" extension, and choose the file.

**"yt-dlp not found" / downloads fail right after a YouTube change**
Press **Settings → YouTube → Update now**. Scanarr also updates yt-dlp once a day by itself (it needs internet access to pypi.org).

**A YouTube movie has an empty title in Unsorted**
Clickbait titles and videos without a year can't be read reliably, so Scanarr asks instead of guessing. Type the title and year in Library → Unsorted and Organize. With a CSV list in **+ Add** you can give the exact title, year and language up front.

## Subtitles

**No subtitles were downloaded**
Add your OpenSubtitles API key and account in Settings → Connections. If no good subtitle exists yet, Scanarr keeps looking for 7 days. A wrong or out-of-sync subtitle can be swapped under **Logs → History → Subs**.

## Updates

**"Update now" isn't shown**
Updates from inside Scanarr need the updater you can switch on in the wizard (it's on by default). Without it, start the wizard again and choose *Update to the latest version*.

**An update didn't start**
Scanarr backs up your settings before updating, and if the new version doesn't start, the old one comes back by itself. Check the log for the reason and report it.

## Getting the log

| Where | How |
|---|---|
| Docker Desktop (Windows / Mac) | Containers → `scanarr` (or `scanarr-setup`) → **Logs** |
| UGREEN NAS | Docker → Container → `scanarr` → **Log** |
| Synology | Container Manager → Container → `scanarr` → **Log** |
| Terminal | `docker logs scanarr` (or `docker logs scanarr-setup`) |

Scanarr's own Log (the list icon in the app) shows what it did with each download.

Before you paste a log in an issue, remove passwords and API keys. Scanarr doesn't print API keys, but the `SETUP LOGIN` and *Scanarr web login* lines do contain passwords.

## Library and NSFW

**An adult release ended up in Movies**
Since 1.7, adult releases go to `Extras/` even when the indexer labels them Movies (an XXX tag, a known studio name, or the `Studio.24.11.30.Name` pattern). For older ones, press **Check Collection** in Library → Unsorted: they show up as *Fix · NSFW in Movies*. Tick and Organize, and the .nfo is removed so Jellyfin doesn't show them. If one still slips through, set its type to **NSFW**: Scanarr remembers that studio for next time.

**Where is Scanarr's memory, and can I delete it?**
`scanarr-memory.json` in Scanarr's Config folder (Settings → System → Backup shows the exact path and has a download button). It holds the rules Scanarr learned from your choices and a record of what you organized. Clear log doesn't touch it. Deleting it is safe: Scanarr starts a new one.

**Recycle is getting big**
Nothing in Library is ever deleted: recycled items go to `Collection/Recycle`. Empty that folder yourself (from your computer or the NAS's file manager) when you're sure.
