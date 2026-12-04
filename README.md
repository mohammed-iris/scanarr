# Scanarr

[![tests](https://github.com/mohammed-iris/scanarr/actions/workflows/ci.yml/badge.svg)](https://github.com/mohammed-iris/scanarr/actions/workflows/ci.yml)
[![latest release](https://img.shields.io/github/v/release/mohammed-iris/scanarr)](https://github.com/mohammed-iris/scanarr/releases/latest)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

One search box for every indexer in Prowlarr: movies, TV, music, software, books, anything. Press **Download**, and Scanarr sends the torrent to qBittorrent and files the result in the right place.

- **Movies and TV** get subtitles and a clean name, with no artwork or metadata files:
  `Movies/Inception (2010)/Inception (2010).mkv` + `.en.srt`, and `TV/Breaking Bad/Season 01/Breaking Bad S01E01 - Pilot.mkv` + `.en.srt`
  (the episode title comes from TMDB; without a TMDB key or a known title it's just `Breaking Bad S01E01.mkv`)
- **Everything else** lands in its own folder with the original name: `Audio/`, `Books/`, `Software/`, `Games/`, `Extras/` (adult), `Other/`
- **No seeding.** Finished torrents are removed from qBittorrent and the files are kept.

![Search: every indexer at once, best result first, with what it will be saved as](docs/screenshots/search.png)

<table>
<tr>
<td width="50%"><img src="docs/screenshots/downloads.png" alt="Downloads: live progress, finished downloads with their clean names"><br><sub><b>Downloads</b> - live progress; finished ones show their new name</sub></td>
<td width="50%"><img src="docs/screenshots/files.png" alt="Files: browse the Collection folder"><br><sub><b>Files</b> - your Collection, with Refresh and Organize now</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/renamed.png" alt="Activity: every rename, each with Undo"><br><sub><b>Activity → Renamed</b> - every rename, with subtitles and Undo</sub></td>
<td width="50%"><img src="docs/screenshots/folders.png" alt="Settings: change where Temp and Collection are"><br><sub><b>Settings → Library</b> - move Temp or Collection without the wizard</sub></td>
</tr>
</table>

<p align="center"><img src="docs/screenshots/phone.png" width="260" alt="Scanarr on a phone"><br><sub>On a phone</sub></p>

<sub>Screenshots use open and public-domain films (Sintel, Big Buck Bunny, Night of the Living Dead) as sample data.</sub>

## Install

Install Docker, start the setup wizard, answer its questions. That's it. Same steps on Windows, Mac, Linux and a UGREEN NAS: **[INSTALL.md](INSTALL.md)**.

**Double-click setup** for Windows, Mac and Linux: download it from the [latest release](https://github.com/mohammed-iris/scanarr/releases/latest). It asks for a parent folder, creates Config/Temp/Collection in it, pulls the newest Scanarr and opens the wizard, signed in, with your folders filled in. On a NAS, paste one compose file into its Docker app ([INSTALL.md](INSTALL.md)).

The wizard sets up Scanarr, qBittorrent and Prowlarr connected to each other, with:
one login for all three, qBittorrent's and Prowlarr's pages opened through Scanarr (no ports of their own), folders set, low upload while downloading and no seeding afterwards, your indexers added.

```
Temp/                          <- unfinished downloads only (SSD)
  Prowlarr/  QBit/  YouTube/
Collection/                    <- finished files (HDD)
  Unsorted/                    <- finished movie/TV downloads + files you drop in by hand: Scanarr sorts them
  Movies/<Language>/Title (Year)/Title (Year).mkv  (+ subtitles, .nfo)
  TV/<Language>/Show/Season 01/Show S01E01 - Episode Title.mkv
  Extras/<Studio>/Studio - Title (2023).mkv
  YouTube/<channel>/   Music/<artist>/<album>/
  Audio/ Books/ Software/ Games/ Other/
```

Search has three sources: **Prowlarr** (your indexers), **QBit** (qBittorrent's own search plugins, also used by itself when Prowlarr is down) and **YouTube**. One **+ Add** box takes magnets, `.torrent` files, video links and CSV lists.

YouTube downloads (Search → **YouTube**: a link, a playlist, a search or a whole CSV list) go to `Temp/YouTube`, then as a **Movie** through Unsorted into `Movies/<Language>/`, as a **Video** into `YouTube/<channel>/`, or as **Audio** into `Music/<artist>/<album>/`.

Sorting is a move inside Collection, so it's instant, and only one copy exists. The language is the film's original language (from TMDb). Each movie gets a small `.nfo` with its TMDb id, so Jellyfin shows the right film and poster.

**Help:** [Install guide](INSTALL.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) · [What's new](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Keeping the HDD asleep

Scanarr wakes the HDD only when it has to. Here's every case where it could, and what it does instead:

| Action | Touches the HDD? |
|---|---|
| Searching | No: Prowlarr is queried over the internet |
| Sending a download | No: the magnet goes to qBit, which downloads into **Temp (SSD)** |
| Watching qBit (every 30 s) | No: qBittorrent's API only |
| "Already in your library?" check | No: answered from Scanarr's database on the SSD |
| Free-space check | No: Collection's free space comes from qBit's own report; Temp is the SSD |
| Fake-file guard, dead torrents | No: qBit API (dead partial files sit in Temp) |
| Missing-subtitle retries | Search: no (uses the file fingerprint stored at download time). Saving: parked on the SSD until the HDD is awake |
| **A download finishes** | **Yes, once.** qBit moves it to Collection (HDD) anyway; Scanarr renames it and adds subtitles in the same moment |
| Housekeeping (Unsorted scan, saving parked subtitles, library index) | Only while the HDD is already awake from a finished download (default). Or daily at a time, or only on "Check now" |
| Undo, approving a review, "Check now" | Yes, because you asked for it |

**No seeding** matters too: finished torrents are removed from qBit, so qBit never reads from the HDD to upload.

If something finished in qBit but its files aren't on disk, Scanarr checks a few times with growing gaps (1 min → 1 h) and then lists it under *Needs review*, instead of checking the disk forever.

Keep the Config folder on the **SSD** (the wizard recommends it). If you use Jellyfin, turn off its real-time library monitoring and schedule library scans, or it will wake the HDD itself.

**Big libraries (8-16 TB):** Scanarr keeps an index of your Movies/TV on the SSD. On a NAS (Linux) it follows file changes as they happen, so it rarely rescans; elsewhere, rescans only re-read folders that changed. A large `Unsorted/` catch-up runs in batches with progress in the status bar, and new downloads are still handled in between.

## What's new in 1.3

- **New look:** quieter, Obsidian-style layout. A slim icon rail (Search, Watchlist, Downloads, Files; at the bottom **Activity** with tabs for Needs review, Renamed and Log, and **Settings** with Settings and Apps), no title bar, the search box at the top of the results, and a status bar with the essentials: Prowlarr and qBittorrent, speeds, active/done downloads, free space, version.
- **Filter sidebar:** category, quality, size range, when it was added, hide switches (CAM/TS, too small, no seeders, already in library), indexers and language. On a phone it opens as a bottom sheet.
- **In library:** results you already have are marked (from the index on the SSD, so the HDD stays asleep), and can be hidden.
- **Grouped versions:** all releases of the same title fold into one row, best first; `▸ 9 more` opens the rest. Turn it off under Results.
- **Presets:** save a set of filters (e.g. "Movies 1080p, under 5 GB") and apply it with one click. Stored in settings, so the phone and the laptop share them.
- **Files:** browse Collection. Category folders and what's in them come from the index (no HDD wake-up); deeper folders are read when you open them. The path is shown as your computer sees it if you set *Path on your computer* in Settings → Library (e.g. `\\UGREEN-NAS\Media`).
- **"Ready" on your phone:** with ntfy set up, you get *Ready: Inception (2010) · subs EN* when a download is renamed and on disk. Never for Extras. Settings → Notifications.
- **Settings in tabs:** Connections, Library, Automation, Notifications, System. Explanations hide behind a small ⓘ.
- **Downloads:** progress bars only while downloading; finished ones just say *On disk*.

## Extras

- **Extras:** adult downloads use the discreet name *Extras* everywhere: the folder, the qBittorrent category and the app's labels. Downloads saved in an old `XXX` folder are moved into it once.
- **Readable names for Extras and Other:** format tags are dropped when a download finishes: `Studio.2023.Title.XXX.1080p.HEVC.x265-GRP` becomes `Studio - Title (2023)`, dates like `24.11.05` become `(2024-11-05)`. No database needed, every rename can be undone, and it can be turned off in Settings → Library → Organizing.
- **Filters you can see:** active filters show as chips above the results (✕ removes one, *Reset* clears them), and the filters panel can be hidden with ☰ Filters.
- **Language filter:** English, Malayalam, Tamil, Hindi, Telugu and more, read from the release name.
- **Finished downloads stay listed** in Downloads with their new name, even after they're removed from qBittorrent. No seeding states or ratios, since nothing seeds. Your folders are under **Files**.
- **One row per release:** the same torrent found by several indexers is shown once, with `+2` and the indexer names.
- **Quality** is read from the release name (2160p / 1080p / 720p, otherwise "SD / ?"); ⚠ small catches files far too small for what they claim.
- **Junk filter:** CAM, TS and screener releases are hidden by default. Results that are far too small for their claimed quality get a ⚠ flag (hide them too if you like).
- **★ Best:** the result with the best mix of your preferred quality, a sensible size and plenty of seeds. Set preferences in Settings → Prowlarr → Search preferences.
- **Peek files:** see what's inside before downloading. qBit fetches only the file list, with warnings for program files, archives and "password" files. Untick what you don't want (e.g. pick episodes from a season pack), then download.
- **Subs:** in Renamed, if a subtitle is wrong or out of sync, pick another. ✓ marks ones made for that exact file.
- **qBittorrent options** (Settings): speed limits, slower speeds (on now or on a schedule), queue, seeding limits and the torrent port, saved straight into qBittorrent. qBittorrent's own page (Apps → Open qBittorrent) works too.
- **FlareSolverr** (optional, in the setup wizard): for indexers behind Cloudflare (e.g. 1337x). Scanarr wires it into Prowlarr for every indexer (it's only used when a site shows the Cloudflare check) and shows it in Apps; Indexer health says when a failure looks like a Cloudflare block.
- **Command palette:** Ctrl+Shift+P or Ctrl+K.
- **Backup:** Settings → Backup downloads one file with settings and history, and restores from it.
- **Indexer health:** response time and success rate per indexer. Failing ones are skipped for 30 min, and you can "Retry now".
- **Apps:** open qBittorrent and Prowlarr (no extra login), see versions, whether your torrent port is reachable, update notices with **Update now**, and a QR code to open Scanarr on your phone.
- **Disk-full guard:** downloads pause before Temp or Collection fills up, and resume by themselves when there's room.
- **Slower downloads during set hours:** e.g. keep the internet free in the evening (Settings → Schedule).
- **Add torrent:** **+ Add torrent** (or drop a `.torrent` file anywhere on the page): paste a magnet link or pick a `.torrent` file. Scanarr shows the name, size and biggest files, guesses the type (you can change it) and the clean name, then sends it to qBit like a search result.
- **Test buttons** for the TMDb key and the OpenSubtitles key and login (shows how many subtitle downloads are left today).
- **Watchlist:** search, set filters, then **☆ Watch this search**. It's re-checked every 12 h (internet only). New releases appear under Watchlist and, if you set an **ntfy** URL, on your phone. Nothing downloads by itself.

## Using it

- **Search:** press `/`, type, hit Enter. Filter by category (Extras hidden by default), quality, seeders or indexer. `↑ ↓` selects, and `Enter` or double-click downloads. The details panel shows the final name, warns if you **already have it**, and lets you change the type.
- **Downloads:** pause, resume, recheck and remove (optionally with files). Ctrl- or Shift-click selects several, Ctrl+A selects all, `Del` removes.
- **Needs review:** anything Scanarr isn't sure about. Fix the name and approve. Nothing is touched until you do.
- **Renamed:** every rename, each with **Undo**. An undone movie or episode goes to Unsorted and waits in Needs review, so you can give it the right name.
- **Re-organize library** (Settings → Library → Organizing): gives files already in Movies and TV the current clean names, e.g. adds episode titles to older episodes. Preview first, then Apply; unsure files are left alone and every rename can be undone.
- **Log:** blocked fakes, dead torrents, subtitle retries, errors. **Clear log** forgets every download name (Log, finished downloads, Renamed history, recent searches) whenever you like.
- **Status bar:** qBittorrent, Prowlarr, free space in Temp and Collection, OpenSubtitles quota, review count.

## What makes it resilient

1. **Safe renaming:** Scanarr waits until qBit has fully moved the files out of Temp and every file is on disk at full size. It never overwrites an existing file, and every rename can be undone.
2. **Needs review:** unclear names, no TMDb match or a name clash go to review instead of being guessed.
3. **Fake-file guard:** movie and TV torrents containing `.exe`, `.scr`, `.lnk`, `.bat` and similar are removed as soon as their file list is known.
4. **Disk space check:** a download is refused if it would leave less than the reserve free (default 2 GB). You can override it per download.
5. **Dead torrents:** no progress for 6 hours means flagged, or removed if you choose.
6. **Subtitles first:** searched on the original downloaded file (exact file hash plus release name) before renaming. Subtitles shipped inside the torrent are used first. Missing ones are retried daily for 7 days.
7. **Catch-up:** after a restart, everything that finished in the meantime is processed. The `Unsorted/` drop folder handles files you add by hand.
8. **Duplicate warning** before you download something you already have.
9. **Login:** the username and password are printed at every start (`docker logs scanarr`, or the Scanarr window on Windows). You can fix them with `SCANARR_USERNAME` / `SCANARR_PASSWORD`.
10. **Health at a glance** in the status bar.

**Torrents added directly in qBittorrent** are handled too (switchable in Settings). Movies and episodes are detected from the file name and renamed. Anything else is left where qBit saved it, and the torrent is removed so it stops seeding.

## Phone: magnet links straight to Scanarr

- **Android app** (`scanarr.apk` on each [release](https://github.com/mohammed-iris/scanarr/releases/latest), also linked in Settings → Phone & magnet links). Tap a magnet link in any browser, open a `.torrent` file, or *Share → Scanarr*, and it opens Scanarr's Add dialog. It works over plain `http://` on home Wi-Fi. On first start, enter the address you use at home (e.g. `http://192.168.1.20:9797`) and, optionally, your Tailscale address for when you're out (`http://scanarr:9797`, or `https://scanarr.<your-tailnet>.ts.net` with Tailscale HTTPS on; needs the Tailscale app on the phone). The app tries home first and switches by itself, with an *Open Tailscale* button if neither answers. Install it by allowing "Install unknown apps" for your browser.
- **Without the app:** install Scanarr from the browser (*Add to Home screen*), then long-press a magnet link → *Share* → *Scanarr*. Android only offers this when Scanarr is opened over **https**: tick *Tailscale → HTTPS* in the setup wizard and open `https://scanarr.<your-tailnet>.ts.net` (turn on MagicDNS and HTTPS Certificates once in the Tailscale admin console).
- **Desktop browsers:** Settings → Phone & magnet links → *Open magnet links with Scanarr* (needs https or localhost).

## Releases

Push a tag `vX.Y.Z` matching `app/version.py`: GitHub Actions runs the tests, builds the image for Intel/AMD and ARM, publishes `ghcr.io/mohammed-iris/scanarr:X.Y.Z` and `:latest`, and creates a release with the Android app attached. Each release pins the qBittorrent and Prowlarr versions it was tested with (`app/stack.py`), and updates move to those together.

**Android signing key** (once, so app updates install over the previous version): create a key and add it as repository secrets (Settings → Secrets and variables → Actions):

```bash
keytool -genkeypair -keystore scanarr.jks -alias scanarr -keyalg RSA -keysize 2048 -validity 10000
```

`ANDROID_KEYSTORE_B64` = output of `base64 -w0 scanarr.jks`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` = `scanarr`, and `ANDROID_KEY_PASSWORD` (if different). Keep `scanarr.jks` safe: a lost key means uninstalling the app to update it. Without the secrets, the APK is signed with a throwaway key.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for the details.

```
pip install -r requirements.txt pytest
CONFIG_DIR=./config python -m app serve      # Scanarr on :9797
python -m app setup                           # setup wizard on :9700 (needs Docker)
pytest -q
cd android && ./gradlew assembleRelease    # Android app (needs the Android SDK and JDK 17)
```

## About

Scanarr is made by **Mohammed Iris** and is open source under the [MIT License](LICENSE). In the app, **Apps → About** shows the version, links and credits.

### Credits

Scanarr sets up and talks to these projects; each keeps its own license:

- [qBittorrent](https://www.qbittorrent.org): downloads (GPL-2.0)
- [Prowlarr](https://prowlarr.com): indexer search (GPL-3.0)
- [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr): Cloudflare pages (MIT)
- [OpenSubtitles](https://www.opensubtitles.com): subtitles
- [TMDB](https://www.themoviedb.org): movie and TV details
- [FastAPI](https://fastapi.tiangolo.com): web server (MIT)

This product uses the TMDB API but is not endorsed or certified by TMDB. Scanarr is not affiliated with qBittorrent, Prowlarr or OpenSubtitles.
