# Changelog

What changed in each version of Scanarr. The newest version is at the top.
Updates install from inside Scanarr (Apps → **Update now**); see [INSTALL.md](INSTALL.md) for a fresh setup.

## [Unreleased]

## [1.9.6] - 2026-12-23

### Security
- **A password changed in Settings stays changed.** On wizard installs, the password from the compose file came back at the next request, so the old one kept working. The compose password now counts once, and again only if you change it there.
- **Wrong-password limit can't be bypassed** with a made-up address. Behind your own reverse proxy, set `SCANARR_TRUSTED_PROXIES` to its address so Scanarr sees the real visitor.
- Torrent and file names can't run code in the page. Pages send security headers. Settings, backups and cookie files are readable only by Scanarr. The Android app no longer goes into Google backups.

### Fixed
- **A damaged backup is refused** and nothing changes; before, restoring one could lock you out.
- Passwords with a `$` work in the compose file.
- An error page or empty reply from a subtitle site is no longer saved as a subtitle.
- A YouTube video that couldn't be filed is downloaded again on retry.
- When qBittorrent or a folder is unavailable, the message says so instead of "Internal Server Error".

### Changed
- Buttons, fields, corners and switches look the same on every page, sign in and setup included.

## [1.9.5] - 2026-12-07

### Fixed
- **Collection folders now open from the Unsorted tab.** Clicking Movies, TV, Extras or Other in the sidebar while on Unsorted switches to the Collection tab and opens that folder; before, nothing happened.

### Added
- **Set language for several files at once.** Tick movies or shows in Unsorted and pick **Set language** next to Set type. The language you choose now wins over the database's original language, for one file or many.
- **Edit a suggested fix.** A *Fix* row has an **Edit** button: the file moves to Unsorted (status Returned), where its name, title, type and language can all be changed before Organize.

### Fixed
- A returned file with a problem to fix (for example no year) showed as *Pending* instead of *Returned*.

### Changed
- **Unsorted toolbar:** *Scan Unsorted* is now the same **⟳ Refresh** icon as in the Collection tab, *Check Collection* is **Find fixes**, and the *Select all Pending* button is gone (the checkbox in the header selects all; Organize counts only what's ready).
- **Subtitle limit is shown.** When OpenSubtitles' daily download limit is reached, the status bar says "Subtitles · limit reached", Scanarr stops asking while the limit is in the way, and subtitles that are still missing are looked for again within the hour instead of the next day.

## [1.9.4] - 2026-12-07

### Changed
- **Movie or show is checked against the databases.** A download added as a movie is looked up as both a film and a show, and filed as a show when that matches clearly better (for example a documentary series without S01E01 in its name). A name with `Part 1`, `Season` or several videos always gets the check. Without a TMDb key, Wikidata and TVmaze answer.
- **Episodes without `S01E01`.** `Part 1`, `Ep 3` and `Show - 02 - Title` give the episode number for a show.

## [1.9.3] - 2026-12-07

### Fixed
- **Adult torrents always go to Extras.** A torrent added as Other (or with no type) that is adult is filed in `Extras/`, like Movies and TV already were. Scanarr's Knaben and The Pirate Bay plugins now pass on the site's adult category, so search knows it too.
- **The tracker's `.nfo` and `.txt` files are removed** from finished Extras and Other downloads, as they already were for Movies and TV. A single adult video is filed as `Extras/<Studio>/Name.mp4`, without a folder around it.
- **A rejected OpenSubtitles login no longer leads to "429 Too Many Requests".** After a failed login Scanarr waits 15 minutes (or as long as OpenSubtitles asks) before trying again, and downloads subtitles without login in the meantime. Settings → Test still checks the login right away, and says to use your username if an email was entered.

### Changed
- **One name for adult content: Extras.** Search results, the category filter, Set type and the badges all say Extras, the same as the folder. Search still shows every result.

## [1.9.2] - 2026-12-07

### Fixed
- **Saving or deleting a filter preset could blank other settings.** If Settings hadn't been opened since the page loaded, the empty Settings form was saved along with the preset: qBittorrent's address (searches then failed with "Request URL is missing an 'http://' or 'https://' protocol"), its API key and YouTube's quality, pause and retries. The page now saves the form only after Settings has filled it, and Scanarr never replaces a working qBittorrent address with a blank one. If this happened to you, open Settings and enter qBittorrent's address again (default `http://qbittorrent:8080`), or restore the backup Scanarr saved before the update.

## [1.9.1] - 2026-12-07

### Fixed
- **A new search no longer shows the previous search's results first.** Starting a search stops the one still running, and the list clears straight away instead of keeping the old rows until the new ones arrive.

### Added
- **Live search progress.** While a torrent search runs, each site shows how many results it has found so far, which sites have answered and how many seconds have passed. A site that doesn't answer within the time limit is marked as skipped, so you can tell a slow site from a stuck search. The finished search keeps a per-site summary.

### Changed
- **Each site is searched on its own,** so a slow site no longer holds up the others.
- **Other search plugins are turned off once.** After the update, qBittorrent plugins other than Scanarr's (Knaben, The Pirate Bay, YTS) are turned off one time, so a search waits only for these three. They stay installed: turn any of them back on in qBittorrent's search plugins or Settings, and Scanarr won't turn them off again.

## [1.9.0] - 2026-12-07

### Changed
- **A simpler stack: Scanarr, qBittorrent and the init container (plus the optional updater).** qBittorrent's search plugins do all the torrent searching; Scanarr keeps the library, organizes and finds subtitles.
- **Search has two tabs: Torrent and YouTube.** The separate Prowlarr and QBit tabs are gone.
- **Adult results are shown by default and listed as "Adult" in search.** Once downloaded they're still filed in `Extras/`.

### Removed
- **Prowlarr, FlareSolverr, Jellyfin and Tailscale are no longer part of the stack.** When you update from Scanarr (Apps → **Update now**), the updater takes their containers out and their settings are dropped from the compose file. Their settings folders (`Config/prowlarr`, `Config/jellyfin`, `Config/tailscale`) stay on your disk until you delete them. To keep using Jellyfin or Tailscale, install them as separate apps; Scanarr still writes `.nfo` files for Jellyfin/Kodi, and the Android app still supports a Tailscale address.
- Settings → Prowlarr and the **With Prowlarr, also use them** option. Extra Torznab feeds (for example from Jackett) still work.
### Added
- **Scanarr's own search plugins** for Knaben, The Pirate Bay and YTS (`plugins/` in the repo). Scanarr installs them into qBittorrent and checks for newer versions every day, so a fix for a site that changed arrives without a Scanarr update. The Pirate Bay plugin gives magnet links with the torrent hash (duplicates merge, "In library" works) and covers all movie and TV categories; the YTS plugin tries YTS's current addresses in turn.
- The search plugins appear in **Indexer health**: **Test all** runs a real search on each one. Apps → **Update search plugins**; Settings → **Install Scanarr's plugins**. Stacks set up before 1.9 get the plugins installed automatically after the update.

## [1.8.2] - 2026-12-07

### Fixed
- **Search page stuck when YouTube was the last tab used.** The page crashed while loading ("Cannot access 'YT' before initialization"), so searching and switching tabs did nothing in that browser.

## [1.8.1] - 2026-12-05

Includes everything planned for 1.8.0, which was never published (its release build failed).

### Added
- **Smarter name matching.** Films and shows are identified by searching TMDb, Wikidata (no key needed) and TVmaze (TV) with every likely title in the name, then scoring the results by title words, year, original language and popularity. Cast names and marketing words are ignored without word lists.
- **File hash lookup.** With an OpenSubtitles key, the file's hash identifies the exact film before any name matching.
- **OMDb** as an optional extra source (free key).
- Corrections you made before also apply to similar names.
- **Check Collection** corrects wrong years in filed names, using the language folder as a hint.
- Settings → Library → *Name lookup* to turn each source on or off.
- `tools/ui_walkthrough.py`: browser check of the main screens with mocked data.
- [Design principles](docs/DESIGN-PRINCIPLES.md) with a copy checklist.

### Changed
- Shorter, clearer text throughout the app, setup wizard and sign-in page.
- README, INSTALL and Troubleshooting rewritten for quicker scanning.

### Fixed
- Unsorted: a missing year no longer blocks Organize; the item is filed as `Movies/Title/`.
- Unsorted: **Select all Pending** is always in the toolbar, not only after selecting something.
- Video-site file names (`Untitled List … | Title | cast | Full Movie`) are reduced to the film title. **Scan Unsorted** re-plans items still waiting with such names.
- Selection bars stay visible with their buttons greyed out when nothing is selected. **Wrong match?** and **Organize this** are greyed out instead of hidden.
- **The updater now updates itself.** Its helper ran without permission to use Docker, so the updater stayed on the version it was installed with. *After installing 1.8.1, restart the updater once* (wizard → Repair, or `docker compose -f <stack>/compose.yml up -d --no-deps updater`); later updates keep it current on their own.

## [1.7.3] - 2026-12-05

### Subtitles before you organize
- In *Ask me first* mode, subtitles are now searched while an item is **Fetching**, on the original file. Unsorted shows them (`subs en, ml`), and the panel says which were found and which weren't yet, so you know before pressing Organize. Organize puts the found ones next to the renamed file; missing ones are searched again then, and daily after. If you change an item to NSFW or Other, the found subtitles are dropped.

### Toolbars
- **Grouped toolbar** on every page (Downloads, Collection, Unsorted, YouTube, History, Log): same height and shape, an icon on each, related actions joined in one block, Recycle/Remove on its own in red, Clear on the right. Set type looks like the other buttons.
- Buttons stay visible and turn grey only when they can't apply right now (e.g. Rename with two items selected, Pause on a paused torrent). **Wrong match?** appears only with a TMDb key, and **Organize this** only when the item has everything it needs.
- The Collection's main folders (Movies, TV...) have no checkboxes: they can't be renamed, moved or recycled.

### Tests
- **Testbench** (`tests/test_endpoints.py`): drives the whole Library through the API the way the web page does: Unsorted → change → Organize, every Collection action, Set type NSFW, Check Collection, the memory file, clear error messages instead of 500s, every page-load request answering, and the page scripts parsing.

## [1.7.2] - 2026-12-05

### Fixed
- **Send back to Unsorted** showed "Internal Server Error". **Organize** and **Check Collection** had the same underlying problem (they could stop without saying why). They now load your folder settings first, and if something does go wrong, Unsorted shows the reason next to Check Collection.

## [1.7.1] - 2026-12-05

### Fixed
- **Scanarr wouldn't start after updating** (it restarted over and over, exit code 135). A leftover database helper file (`scanarr.db-shm`), damaged when the container was stopped, made it crash as soon as it opened its history. That file is now cleared at every start (SQLite rebuilds it), and Scanarr tidies the database when it shuts down. Nothing is lost.

## [1.7.0] - 2026-12-05

The app is now in blocks: **Search**, **Downloads**, **Library**, then **Logs** and **Settings**. Nothing moves into your Collection until you say so.

### Library
- **Collection** tab: the file explorer for every folder, including Unsorted and a new **Recycle** folder. Select with checkboxes, Ctrl+click, Shift+click, Shift+↑/↓ or Ctrl+A, then **Rename**, **Move to**, **Set type**, **↩ Send back to Unsorted** (the undo) or **Recycle** (nothing is deleted). Plus **New folder**, a filter box, and double-click to open folders.
- **Unsorted** tab (replaces Needs review): everything waiting for your OK, with a poster, what it will become, and its status: **Pending**, **Fetching**, **Returned** (sent back from the Collection) or **Fix** (from Check Collection). Items missing something stay Pending with a short note.
- **Change anything before it moves:** type (Movie, TV, NSFW, Other), title, year, language and file name. **Wrong match?** lists other TMDb results to pick from. The panel shows exactly what Organize will do.
- **Organize** moves the ticked items: it creates the folders, renames, adds subtitles and an .nfo, and removes leftovers.
- **Check Collection** (replaces Re-organize) suggests better names, language folders, and NSFW files sitting in Movies or TV. They appear as **Fix** to tick and Organize.
- **Ask me first** is the new default (Settings → Library → Moving files into the Collection). Choose Automatic to have Scanarr file what it's sure about by itself.

### NSFW
- Adult releases go to **Extras** even when the indexer files them under Movies: an "XXX" tag, a known studio name first, or the `Studio.24.11.30.Name` pattern. They get no .nfo and no subtitles. Checked against lookalikes such as *Bang Bang (2014)* and *Private Practice*.
- Your existing MylfLabs-style files in Movies show up under **Check Collection** as "NSFW in Movies".

### Scanarr memory
- Scanarr quietly learns from your choices: a studio you set to NSFW, a match you corrected. It also keeps a record of everything you organize, so it decides better next time. Stored as one JSON file in the Config folder (`scanarr-memory.json`). Download it in Settings → System → Backup to keep it or give it to an AI chat. Clear log doesn't touch it; delete the file if it gets big.

### Consistent everywhere
- One tab style for every page: Downloads (**Torrents | YouTube**), Library (**Collection | Unsorted**), Logs (**Log | History**) and Settings (**Settings | Apps**). The same selection bar, checkboxes and buttons everywhere.
- Watchlist is at the top of the Search sidebar. The warning triangles are gone.
- On a phone, Unsorted shows cards (long-press to select) and the editor opens as a bottom sheet.
- The separate **Import CSV** button is gone: **+ Add** takes CSV rows or a .csv file.

## [1.6.0] - 2026-12-04

A new look, the same on every page, and an app that feels like a program instead of a web page.

### New look ("Graphite")
- **One shared theme** for the app, the sign-in page, the setup wizard, popups and Settings: layered dark greys, purple accent, rounded corners and soft shadows. All colours live in one file (`theme.css`).
- **Inter font bundled** with the app, so it looks the same on Windows and on the NAS, even offline. Numbers line up in columns.
- Sidebar sections are rounded groups. Toggles, buttons and tabs are larger, with hover feedback.
- **Seed counts are coloured**: green (20+), amber (5–19), red (1–4).
- App icons (browser, installed app, Android) use the new purple.

### Feels like software
- **Live updates:** the server now pushes download progress and status to the app as they change (every 2 s), instead of the app asking every 10–30 s. If the live connection drops, the old checking takes over until it's back.
- **Loading placeholders:** while a search runs, the results area shows soft placeholder rows instead of old results or a blank table.
- Smooth fade between pages and popups, and buttons and menus no longer get highlighted like text when clicked.
- **Install app:** when the browser offers it, an "Install app" button appears in the status bar. It opens Scanarr in its own window with no browser bar. Chrome and Edge offer this on `localhost` or https (for example through Tailscale).

## [1.5.1] - 2026-12-04

Polish for the search page and Re-organize, plus a code sweep.

### Search page
- **New search bar:** Prowlarr / QBit / YouTube sit inside the bar, with a **✕** to clear (or press Esc). The "Filter results…" box now sits next to the search bar, and the sidebar collapse button is gone.
- **Recent searches** drop down when you click the empty search box. Use the arrow keys and Enter, or ✕ to forget one.
- **Paste a link and it just works:** a magnet or .torrent link opens Add, and a YouTube video or playlist link opens on the YouTube tab.
- **Each tab keeps its own search.** Switching between Prowlarr, QBit and YouTube no longer throws away your results.
- **Helpful empty results:** when nothing is found, buttons offer to try qBittorrent's plugins or YouTube with the same words.

### YouTube
- **YouTube filters are now in the sidebar**, using the same switches and buttons as the torrent filters: length, views, hide downloaded/live/trailers/dubbed, sort, results per search, language and channel. Your choices are remembered.
- The Uploaded column is gone.
- **Smarter movie names:** clickbait titles ("🔥 This Action Movie Will…") and actor-name titles are spotted. Scanarr then leaves the title box empty and asks you to type the movie's name instead of guessing wrong. "Dubbed in Hindi" no longer sets the language to Hindi.

### Re-organize
- **Apply now shows a checklist** of every move, with Select all and a filter. Only the ticked files are moved.

### Under the hood
- Faster library lookups for TV shows, and database indexes for the busiest lists.
- Updated FastAPI 0.165.1, uvicorn 0.55.0, httpx 0.29.0 and the GitHub Actions versions. This covers Dependabot PRs #13 and #14, so you can close those.
- Fixed the recent-searches list sometimes closing as soon as it opened.

## [1.5.0] - 2026-12-04

A bigger release: one path for every download, language folders, YouTube, and qBittorrent's search plugins.

**After updating:**
- Your existing movies and shows stay where they are. To move them into language folders, open Settings → Organizing → Re-organize library → **Preview changes**, check the list, then **Apply**.
- Anything still in `Incoming` moves to `Unsorted` by itself.

### Changed
- **One path for every download.** Unfinished downloads stay in `Temp`, one folder per source (`Temp/Prowlarr`, `Temp/QBit`). Finished movie and TV downloads land in **`Collection/Unsorted`** and are sorted from there (identified, subtitles, clean name, filed), exactly like files you drop in yourself. `Incoming` is retired: what's left in it moves to Unsorted automatically. Torrents you add in qBittorrent itself are pointed at `Temp/QBit` and Unsorted too.
- **Language folders:** `Movies/<Language>/Title (Year)/` and `TV/<Language>/Show/`, using the film's or show's original language from TMDb (else a language named in the release). A show you already have stays where it is. **Re-organize library** moves existing movies and shows into language folders, with a preview first. Settings → Organizing → Language folders (on by default).
- **Extras get a folder per studio** (`Extras/<Studio>/Studio - Title (2023)`) when the name has a studio. Ones without stay in `Extras`. No database is used.

### Added
- **Search has three sources: Prowlarr · QBit · YouTube.**
  - **QBit** uses qBittorrent's own search plugins. Its results look and work like Prowlarr's (filters, Best pick, In library, Peek) and download into `Temp/QBit`.
  - **When Prowlarr is down** (unreachable, or every indexer failed), the Prowlarr tab uses the plugins by itself, with an amber note. You can set this to "Always, with Prowlarr" or "Only in the QBit tab" in Settings → qBittorrent search plugins, where you can also install plugins by address, turn them on or off, update and remove them.
- **One Add box for everything.** Paste a magnet, a YouTube (or other video) link, a playlist link or CSV rows, or drop a `.torrent` or `.csv` file, and Scanarr works out what it is: torrents are added, video links open in the YouTube tab, lists open the CSV import. Sharing a YouTube link to Scanarr from your phone works the same way.
- **YouTube downloads** (and Vimeo, Dailymotion, Internet Archive and the other sites yt-dlp knows). Search has a **Prowlarr · YouTube** switch.
  - Search YouTube (with **Full movies only, 70+ min**) or paste a video or playlist link. Each video can be saved as:
    - **Movie:** title, year and language are guessed from the video's name and can be edited. It goes into Unsorted with a note, then into `Movies/<Language>/Title (Year)/` like any movie.
    - **Video:** `YouTube/<channel>/` with an .nfo.
    - **Audio:** `Music/<artist>/<album>/`, MP3/M4A/Opus with tags written in, one file per chapter if you like.
  - **Playlists** list every video with checkboxes.
  - **Import CSV** takes a file or rows pasted from a sheet (Title, Year, Language, YouTube link; Mode and Quality optional). It shows a preview first (ready / in library / already downloaded / bad link) before anything starts.
  - YouTube's own subtitles in your languages are kept, and the usual subtitle search fills the gaps.
  - **Gentle by default:** one download at a time, 60 s between downloads, slow retries (an hour, then two...). Downloads in progress show in **Downloads → YouTube** (cancel, retry).
  - **Safety:** the disk-full and missing-disk guards pause the queue too, a video is never downloaded twice (yt-dlp's archive), and **Clear log** clears finished YouTube downloads.
  - **yt-dlp:** lives in `<Config>/tools/yt-dlp` and updates itself daily (Settings → YouTube → Update now). The image now includes ffmpeg and Deno, which YouTube needs.
  - **Optional `cookies.txt`** for when YouTube keeps asking to "confirm you're not a bot".
- **Renamed → Download list (CSV):** every original name next to its new name and path, as a spreadsheet. Each movie's `.nfo` also keeps its original file name (`<originalfilename>`), so the record stays with the file.
- **Scanarr's own `.nfo` for Jellyfin:** next to each movie (and `tvshow.nfo` per show), with the title, year, original title, plot, language and TMDb id. Jellyfin uses the id to show the right film and fetch its poster. Undo and Re-organize move or remove it with the film. Release `.nfo` and `.txt` files from torrents are deleted. Settings → Organizing → .nfo files.
- **Notes from a source:** a file in Unsorted can come with a small note (`<file>.scanarr.json`) saying what it is: title, year, language, source. The note wins over the file name, and with a title and year no TMDb match is needed. YouTube downloads (next part) use this.

## [1.4.5] - 2026-12-02

### Added
- **Missing-disk guard.** Scanarr keeps a small hidden file (`.scanarr-folder`) in Collection and Temp. If the disk wasn't mounted when Docker started, Docker silently puts an empty folder in its place on the system drive. When Scanarr finds that stand-in folder, it pauses downloads, moves nothing, shows **Folder missing** in red (status bar, Files, a notification) and carries on once the disk is back. If you replaced the disk on purpose, use **Files → This is the right folder**. This doesn't wake a sleeping disk: normally Scanarr only compares the kernel's mount table, and reads the hidden file only when that changes or during housekeeping.
- **Automatic backups:** once a day, settings and history are saved to `<Config>/backups`, and the last 7 are kept (Settings → Backup; 0 = off). Each one can be downloaded and restored like a manual backup.
- **Damage check at startup:** if a power cut damaged the settings or the history database, Scanarr keeps the damaged file under a new name, restores the newest automatic backup and tells you.

## [1.4.4] - 2026-12-02

### Added
- **Test all** (Settings → Indexer health) runs Prowlarr's own test on every indexer. Each row also has a **Test** button and a **Last test** column with the time taken or the reason it failed. Your own Torznab feeds get a basic check instead.
- **Background tests:** every indexer is tested 90 s after Scanarr starts and then every 6 hours. Change this under "Test every indexer every … hours" (0 = off). If a test fails, the status bar shows **Prowlarr · N failing**.
- **Slow or skipped in a search:** Scanarr tests that indexer right away. Its label then shows **test ✓** (probably a one-off; the tooltip shows how long the test took) or **test ✗** (it turns red; the tooltip gives the reason). A test from the last 10 minutes is reused.

### Changed
- If a test passes, an indexer paused for 30 minutes comes back straight away. **Retry now** is now **Test & retry**.

## [1.4.3] - 2026-12-01

### Changed
- **Slow indexers are no longer reported as failed.** Scanarr now waits up to **40 s** for each indexer (was 15 s; settings still on the old 15 s move to 40 s). One that answers after 20 s (half the limit) keeps its results and gets an amber **slow** label. One that hasn't answered by 40 s gets an amber **skipped (no answer)** label for that search only, and Scanarr tries it again next time. Only real errors (blocked, wrong key, site down) show red **failed** and can pause an indexer for 30 minutes. This fixes The Pirate Bay showing "failed" while it works in Prowlarr: its API sometimes takes about 20 s to answer.

## [1.4.2] - 2026-12-01

### Added
- **Clear log** (Activity → Log): forgets every download name Scanarr keeps - the Log, finished downloads on the Downloads page, the Renamed history and recent searches on this device. The database file is rewritten so the names don't linger in it. Downloads still running, items waiting in Needs review and your files are not touched.

### Changed
- **Undo of a movie or episode** puts the file (original name, subtitles too) in **Unsorted** and opens a **Needs review** item with the old name filled in: fix it and approve. Before, it went back to Incoming, where nothing picks it up again. Re-organized library files and tidied Extras names still go back exactly where they were.
- **Files stays current without extra disk reads:** its overview is updated after every rename (finished downloads, Unsorted, Needs review → Approve, Undo, Re-organize library), also when housekeeping is off, and whenever you press Refresh. Nothing re-reads the folders on a timer.

## [1.4.1] - 2026-12-01

### Added
- **Files → Refresh** (count the folders again now) and **Files → Organize now** (rename and file anything waiting: finished downloads and Unsorted).
- **Your folders** shows example Temp and Collection paths for Windows, Mac and NAS / Linux (this device marked), and fills the boxes' hints with them.

### Changed
- "Folders & Renaming" is now called **Organizing**.

### Fixed
- **The updater now updates itself** after each update (and catches up a minute after Scanarr starts if it's behind). Before, it stayed on the version it was installed with, so new features such as *Your folders* answered "updater: Not Found". Updaters from 1.4.0 and older need one `docker compose ... up -d updater` or a wizard Repair; the message now says so.

## [1.4.0] - 2026-12-01

### Added
- Rail: **Activity** (Needs review · Renamed · Log) and **Settings** (Settings · Apps) as grouped buttons with tabs, at the bottom.
- **Double-click setup checks your computer first** (Windows version, memory, virtualization, WSL, Docker, internet, ports, free space) and **offers to install Docker** when it's missing: WSL 2 + Docker Desktop on Windows, Docker Desktop on a Mac, Docker Engine on Linux. One administrator prompt; Windows may need a restart, then double-click again.
- **Settings → Library → Your folders:** move Temp or Collection to another folder or disk without the setup wizard. Scanarr checks the folder, restarts the apps with it and rolls back if anything fails.
- "Completed" is now called **Collection**. New installs create a `Collection` folder; existing installs keep their folder as it is.
- Double-click setup for Windows, Mac and Linux, attached to every release.
- The setup wizard signs you in with a one-click link from its log (no user and password to type), removes itself after 60 minutes without use and 2 minutes after a successful install. `SETUP_USERNAME` / `SETUP_PASSWORD` for a login of your own.
- Logs stay small: at most 3 × 10 MB of Docker logs per container, and Scanarr's Log keeps a year (Settings → Safety & Cleanup).
- A warning when qBittorrent saves into the container instead of your disk, with a button to point it back.
- `CHANGELOG.md`, a [troubleshooting guide](docs/TROUBLESHOOTING.md), `CONTRIBUTING.md`, `SECURITY.md`, issue and pull request templates.
- Dependabot keeps the Python packages, the GitHub Actions and the Docker base images up to date.
- The Docker image describes itself (title, description, license, links) on its GitHub package page.

### Fixed
- The status bar showed "0 need review" when nothing was waiting.
- Security: indexer page links can only be web links; folder names in Settings must be one folder name; setup paths can't use `..`.
- A `|` in the username broke the session right after signing in.
- History cleanup no longer brings back dismissed Unsorted files.
- A damaged magnet link shows a message instead of a server error.
- Faster Unsorted passes with many reviews; saved searches no longer grow forever; the page stops polling in a hidden tab.

### Changed
- The GitHub Actions workflows use the actions' Node 24 versions (no more "Node.js 20 is deprecated" warning).

## [1.3.1] - 2026-12-01

### Added
- Setup wizard: a **This device** choice (Windows, Mac, NAS / Linux), detected for you and changeable.
- Mac support in the setup wizard: `/Users/...` and `/Volumes/...` folders, with a clear message when a folder isn't shared with Docker Desktop.
- INSTALL.md: installing Docker from scratch on Windows, Mac, UGREEN / Synology NAS and Linux.

### Fixed
- Docker Desktop on a Mac was detected as Windows and the wizard only accepted `C:\` paths.
- Repair / Update showed Mac folders as a drive letter.
- Downloads: the progress percentage sat below the bar; it's now a thin bar with the percentage beside it.
- Downloads: Size showed "—" for torrents still fetching their file list (now "…") and for folders (now their real size).

### Removed
- The **Copy path** button in Files.

## [1.3.0] - 2026-12-01

### Added
- New, quieter interface with a filter sidebar.
- Search results grouped by release, with saved filter presets.
- **Files**: browse Completed from Scanarr.
- "Already in your library" check on search results.
- Phone notifications when a download is renamed and ready.

## [1.2.0] - 2026-11-30

### Added
- Episode titles in TV names: `Show S01E01 - Pilot`.
- **Re-organize library**: give files already in Movies and TV the same clean names (preview first, every rename can be undone).
- About card with author, MIT license and credits.

### Changed
- Setup wizard: a new random login every time it starts, printed in its log; it removes itself after a successful install.

## [1.1.0] - 2026-11-30

### Added
- Add torrents by hand (magnet link or `.torrent` file).
- Android app.
- qBittorrent options from inside Scanarr.
- Optional FlareSolverr (for indexers behind Cloudflare) and Tailscale HTTPS.

## [1.0.0] - 2026-11-27

First release: search every Prowlarr indexer in one place, send to qBittorrent, clean names and subtitles for movies and TV, no seeding, and a setup wizard for Scanarr + qBittorrent + Prowlarr.

[Unreleased]: https://github.com/mohammed-iris/scanarr/compare/v1.4.2...HEAD
[1.4.2]: https://github.com/mohammed-iris/scanarr/compare/v1.4.1...v1.4.2
[1.4.1]: https://github.com/mohammed-iris/scanarr/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/mohammed-iris/scanarr/compare/v1.3.1...v1.4.0
[1.3.1]: https://github.com/mohammed-iris/scanarr/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/mohammed-iris/scanarr/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/mohammed-iris/scanarr/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/mohammed-iris/scanarr/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/mohammed-iris/scanarr/releases/tag/v1.0.0
