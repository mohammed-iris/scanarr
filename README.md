# Scanarr

[![tests](https://github.com/mohammed-iris/scanarr/actions/workflows/ci.yml/badge.svg)](https://github.com/mohammed-iris/scanarr/actions/workflows/ci.yml)
[![latest release](https://img.shields.io/github/v/release/mohammed-iris/scanarr)](https://github.com/mohammed-iris/scanarr/releases/latest)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Search, download and organize torrents and YouTube videos from one app. Scanarr works with Prowlarr and qBittorrent and files finished downloads into a clean, Jellyfin-ready library.

![Search](docs/screenshots/search.png)

## Features

- **One search** across Prowlarr indexers, qBittorrent search plugins and YouTube.
- **Review before filing.** Finished downloads wait in Library → Unsorted with the proposed name, folder and subtitles. Edit anything, then Organize.
- **Accurate matching.** Identifies films by file hash and by searching TMDb, Wikidata, TVmaze and OMDb.
- **Clean library.** Proper titles, episode names, language folders, subtitles and `.nfo` files.
- **NSFW separation.** Adult releases go to `Extras/`, even when an indexer labels them as movies.
- **Library tools.** Rename, move, change type, send back to Unsorted, recycle. Every rename can be undone.
- **Safe downloads.** Blocks fake releases, checks free space, flags dead torrents. No seeding.
- **HDD-friendly.** The HDD is only accessed when a download finishes or when you act on the library.
- **Phone support.** Responsive layout and an Android app that opens magnet links.

<table>
<tr>
<td width="50%"><img src="docs/screenshots/unsorted.png" alt="Library → Unsorted"><br><sub>Library → Unsorted</sub></td>
<td width="50%"><img src="docs/screenshots/collection.png" alt="Library → Collection"><br><sub>Library → Collection</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/downloads.png" alt="Downloads"><br><sub>Downloads</sub></td>
<td width="50%"><img src="docs/screenshots/history.png" alt="Logs → History"><br><sub>Logs → History</sub></td>
</tr>
</table>

<sub>Sample data: open and public-domain films.</sub>

## Install

Requires Docker. Runs on Windows, macOS, Linux and NAS devices (Intel/AMD and ARM).

1. Download the setup file for your system from the [latest release](https://github.com/mohammed-iris/scanarr/releases/latest), or deploy [`docker-compose.yml`](docker-compose.yml) on a NAS.
2. Complete the setup wizard. It installs Scanarr, qBittorrent and Prowlarr, already connected.

See [INSTALL.md](INSTALL.md) for full instructions.

## Usage

| Area | Purpose |
|---|---|
| **Search** | Prowlarr, QBit and YouTube tabs. Paste a magnet or video link to add it directly. |
| **Downloads** | Torrents and YouTube downloads with live progress. |
| **Library → Unsorted** | Finished downloads awaiting review. Select items and press **Organize**. |
| **Library → Collection** | Browse and manage organized files. |
| **Logs** | Activity log and rename history with undo. |
| **Settings** | Connections, library, automation, notifications and backup. |

Unsorted statuses:

| Status | Meaning |
|---|---|
| Pending | Ready to organize |
| Fetching | Details and subtitles are being retrieved |
| Returned | Sent back from the Collection |
| Fix | Suggested correction from **Check Collection** |

To file downloads without review, set Settings → Library → *Moving files into the Collection* to **Automatic**.

## Folder layout

```
Temp/                          unfinished downloads (SSD)
Collection/                    finished files (HDD)
  Unsorted/
  Movies/<Language>/Title (Year)/Title (Year).mkv
  TV/<Language>/Show/Season 01/Show S01E01 - Episode.mkv
  Extras/<Studio>/
  YouTube/<channel>/   Music/<artist>/<album>/
  Audio/  Books/  Software/  Games/  Other/
  Recycle/
Config/                        settings, history, backups (SSD)
```

## Disk usage

| Action | HDD access |
|---|---|
| Searching, downloading, monitoring | No |
| Library and duplicate checks | No (SSD index) |
| Download finishes | Once |
| Housekeeping | Only while the HDD is awake (default) |
| Organize, Send back, Check Collection, Scan Unsorted | Yes |

For Jellyfin, disable real-time monitoring and use scheduled scans.

## Documentation

- [Install guide](INSTALL.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Changelog](CHANGELOG.md)
- [Contributing](CONTRIBUTING.md)
- [Security](SECURITY.md)

## Credits

Scanarr is developed by Mohammed Iris and released under the [MIT License](LICENSE).

It integrates with [qBittorrent](https://www.qbittorrent.org) (GPL-2.0), [Prowlarr](https://prowlarr.com) (GPL-3.0), [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) (MIT), [OpenSubtitles](https://www.opensubtitles.com), [TMDB](https://www.themoviedb.org) and [FastAPI](https://fastapi.tiangolo.com) (MIT).

This product uses the TMDB API but is not endorsed or certified by TMDB. Scanarr is not affiliated with qBittorrent, Prowlarr or OpenSubtitles.
