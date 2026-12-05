# Scanarr

[![tests](https://github.com/mohammed-iris/scanarr/actions/workflows/ci.yml/badge.svg)](https://github.com/mohammed-iris/scanarr/actions/workflows/ci.yml)
[![latest release](https://img.shields.io/github/v/release/mohammed-iris/scanarr)](https://github.com/mohammed-iris/scanarr/releases/latest)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

One search box for every indexer in Prowlarr, qBittorrent's own search plugins and YouTube. Press **Download**: Scanarr sends it to qBittorrent, and when it's done it waits in **Library → Unsorted** with the right name, subtitles and folder worked out. Check it, change anything you like, press **Organize**, and it's filed in your Collection.

- **Movies and TV** get subtitles and a clean name, sorted by the film's original language:
  `Movies/English/Inception (2010)/Inception (2010).mkv` + `.en.srt` + `.nfo`, and `TV/English/Breaking Bad/Season 01/Breaking Bad S01E01 - Pilot.mkv`
  (the episode title comes from TMDb; without a TMDb key it's just `Breaking Bad S01E01.mkv`)
- **Nothing moves until you say so** (*Ask me first*, the default). Prefer hands-off? Switch to *Automatic* and only unclear items wait for you.
- **NSFW stays out of Movies and TV:** adult releases go to `Extras/`, even when the indexer filed them under Movies. No .nfo, no subtitles, so Jellyfin never shows them.
- **Everything else** gets its own folder: `YouTube/`, `Music/`, `Audio/`, `Books/`, `Software/`, `Games/`, `Other/`
- **No seeding.** Finished torrents are removed from qBittorrent and the files are kept.

![Search: Prowlarr, QBit and YouTube in one bar; best result first, with what it will be saved as](docs/screenshots/search.png)

<table>
<tr>
<td width="50%"><img src="docs/screenshots/unsorted.png" alt="Library, Unsorted: everything waiting for your OK, with what it will become"><br><sub><b>Library → Unsorted</b> - what's waiting, what it will become; change it, then Organize</sub></td>
<td width="50%"><img src="docs/screenshots/collection.png" alt="Library, Collection: your folders, with multi-select and actions"><br><sub><b>Library → Collection</b> - your folders: rename, move, set type, send back, recycle</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/downloads.png" alt="Downloads: torrents with live progress, YouTube in its own tab"><br><sub><b>Downloads</b> - live progress; Torrents and YouTube tabs</sub></td>
<td width="50%"><img src="docs/screenshots/history.png" alt="Logs, History: every rename, each with Undo"><br><sub><b>Logs → History</b> - every rename, with subtitles and Undo</sub></td>
</tr>
</table>

<p align="center"><img src="docs/screenshots/phone.png" width="260" alt="Scanarr on a phone: Unsorted as cards"><br><sub>On a phone: cards, long-press to select, the editor opens as a bottom sheet</sub></p>

<sub>Screenshots use open and public-domain films (Sintel, Big Buck Bunny, Night of the Living Dead, Nosferatu, Metropolis) as sample data.</sub>

## Install

Install Docker, start the setup wizard, answer its questions. That's it. Same steps on Windows, Mac, Linux and a NAS (UGREEN DXP and DH4300 Plus, Synology, any Docker NAS; Intel/AMD and ARM): **[INSTALL.md](INSTALL.md)**.

**Double-click setup** for Windows, Mac and Linux: download it from the [latest release](https://github.com/mohammed-iris/scanarr/releases/latest). It asks for a parent folder, creates Config/Temp/Collection in it, pulls the newest Scanarr and opens the wizard, signed in, with your folders filled in. On a NAS, paste one compose file into its Docker app ([INSTALL.md](INSTALL.md)).

The wizard sets up Scanarr, qBittorrent and Prowlarr connected to each other, with:
one login for all three, qBittorrent's and Prowlarr's pages opened through Scanarr (no ports of their own), folders set, low upload while downloading and no seeding afterwards, your indexers added.

```
Temp/                          <- unfinished downloads only (SSD)
  Prowlarr/  QBit/  YouTube/
Collection/                    <- finished files (HDD)
  Unsorted/                    <- finished downloads + files you drop in: they wait here for Organize
  Movies/<Language>/Title (Year)/Title (Year).mkv  (+ subtitles, .nfo)
  TV/<Language>/Show/Season 01/Show S01E01 - Episode Title.mkv
  Extras/<Studio>/Studio - Title (2024-11-30).mp4
  YouTube/<channel>/   Music/<artist>/<album>/
  Audio/ Books/ Software/ Games/ Other/
  Recycle/                     <- what you recycle in Library (nothing is deleted)
```

## How it works

1. **Search** (press `/`): **Prowlarr** (your indexers), **QBit** (qBittorrent's search plugins, also used by itself when Prowlarr is down) or **YouTube**. Each tab keeps its own search. Paste a magnet or a video link anywhere and it just works. **+ Add** takes magnets, `.torrent` files, video and playlist links, and CSV lists.
2. **Downloads:** **Torrents** and **YouTube** tabs with live progress (updates arrive by themselves, no refreshing).
3. **Library → Unsorted:** each finished download is looked up (TMDb title and year, original language, episode titles, subtitles) and waits as **Pending**, with a poster and exactly what it will become. Change the type (Movie, TV, NSFW, Other), title, year, language or file name, or pick another TMDb result under **Wrong match?**. Tick what's right and press **Organize**: Scanarr creates the folders, renames, adds subtitles and an `.nfo`, and removes leftovers.
4. **Library → Collection:** your folders. Select with checkboxes, Ctrl/Shift-click or Shift+arrows, then **Rename**, **Move to**, **Set type**, **↩ Send back to Unsorted** (the undo) or **Recycle**.
5. **Check Collection** (in Unsorted) suggests fixes to files already filed: better names, language folders, NSFW files that ended up in Movies or TV. They appear as **Fix** to tick and Organize.

Statuses in Unsorted: **Pending** (ready for you; a short note says if something is missing), **Fetching** (still getting details), **Returned** (sent back from the Collection), **Fix** (from Check Collection).

Sorting is a move inside Collection, so it's instant and only one copy exists. Each movie gets a small `.nfo` with its TMDb id, so Jellyfin shows the right film and poster.

**Scanarr memory:** Scanarr quietly learns from your choices (a studio you set to NSFW, a match you corrected) and keeps a record of everything you organized, so it decides better next time. It's one JSON file in the Config folder (`scanarr-memory.json`): download it in Settings → System → Backup, or give it to an AI chat for insights. Clear log doesn't touch it; delete it if it gets big.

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
| Organize, Send back, Check Collection, "Scan Unsorted" | Yes, because you asked for it |

**No seeding** matters too: finished torrents are removed from qBit, so qBit never reads from the HDD to upload.

If something finished in qBit but its files aren't on disk, Scanarr checks a few times with growing gaps (1 min → 1 h) and then lists it in *Library → Unsorted*, instead of checking the disk forever.

Keep the Config folder on the **SSD** (the wizard recommends it). If you use Jellyfin, turn off its real-time library monitoring and schedule library scans, or it will wake the HDD itself.

**Big libraries (8-16 TB):** Scanarr keeps an index of your Movies/TV on the SSD. On a NAS (Linux) it follows file changes as they happen, so it rarely rescans; elsewhere, rescans only re-read folders that changed. A large `Unsorted/` catch-up runs in batches with progress in the status bar, and new downloads are still handled in between.

## More features

- **Filter sidebar** for torrents (category, quality, size, added, hide CAM/TS, too small, no seeders, already in library, indexers, language) and for YouTube (length, views, hide downloaded/live/trailers/dubbed, language, channel). Active filters show as chips. **Presets** save a set of filters.
- **Grouped versions:** all releases of one title fold into one row, best first. **★ Best** picks the best mix of your preferred quality, a sensible size and plenty of seeds.
- **Already in library** is marked in results (answered from the index on the SSD, so the HDD stays asleep).
- **Peek files:** see what's inside before downloading, with warnings for program files and archives; untick what you don't want.
- **Watchlist** (top of the Search sidebar): saved searches re-checked every 12 h; new releases appear there and, with ntfy, on your phone. Nothing downloads by itself.
- **YouTube** as a **Movie** (through Unsorted into `Movies/<Language>/`), a **Video** (`YouTube/<channel>/`) or **Audio** (`Music/<artist>/<album>/`, tagged); playlists and CSV lists; gentle pace by default.
- **Readable names for Extras and Other:** `Studio.24.11.30.Title.XXX.1080p` becomes `Studio - Title (2024-11-30)`, in `Extras/<Studio>/`.
- **Subs:** in History, swap a wrong or out-of-sync subtitle; ✓ marks ones made for that exact file. Missing ones are retried daily for 7 days.
- **Indexer health:** response time and success rate, **Test all**, periodic tests; slow indexers are marked after 20 s and skipped after 40 s.
- **qBittorrent options** in Settings: speed limits, slower speeds on a schedule, queue, port; plus qBittorrent's search plugins.
- **Apps** (Settings → Apps): open qBittorrent and Prowlarr without another login, versions, torrent port check, **Update now**, and a QR code for your phone. **Install app** (status bar) opens Scanarr in its own window.
- **Logs → Log:** blocked fakes, dead torrents, subtitle retries, errors. **Clear log** forgets download names whenever you like.
- **Backup:** one file with settings and history, plus a daily automatic backup restored by itself if a power cut damages anything.
- **Graphite look** on every page (Inter font, layered dark theme) and a phone layout with a bottom bar.

## What makes it resilient

1. **Safe renaming:** Scanarr waits until qBit has fully moved the files out of Temp and every file is on disk at full size. It never overwrites an existing file, and every rename can be undone.
2. **Ask me first:** nothing moves into the Collection until you press Organize; unclear names, no TMDb match or a name clash are marked instead of being guessed. NSFW never lands in Movies or TV.
3. **Fake-file guard:** movie and TV torrents containing `.exe`, `.scr`, `.lnk`, `.bat` and similar are removed as soon as their file list is known.
4. **Disk space check:** a download is refused if it would leave less than the reserve free (default 2 GB). You can override it per download.
5. **Dead torrents:** no progress for 6 hours means flagged, or removed if you choose.
6. **Subtitles first:** searched on the original downloaded file (exact file hash plus release name) before renaming. Subtitles shipped inside the torrent are used first. Missing ones are retried daily for 7 days.
7. **Catch-up:** after a restart, everything that finished in the meantime is picked up. Files you drop into `Unsorted/` appear in Library → Unsorted (press **Scan Unsorted** on Windows and Mac).
8. **Duplicate warning** before you download something you already have.
9. **Login:** the username and password are printed at every start (`docker logs scanarr`, or the Scanarr window on Windows). You can fix them with `SCANARR_USERNAME` / `SCANARR_PASSWORD`.
10. **Health at a glance** in the status bar.

**Torrents added directly in qBittorrent** are handled too (switchable in Settings). Movies and episodes are detected from the file name and wait in Unsorted like any other download. Anything else is left where qBit saved it, and the torrent is removed so it stops seeding.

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
