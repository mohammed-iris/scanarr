# Changelog

What changed in each version of Scanarr. The newest version is at the top.
Updates install from inside Scanarr (Apps → **Update now**); see [INSTALL.md](INSTALL.md) for a fresh setup.

## [Unreleased]

### Added
- `CHANGELOG.md`, a [troubleshooting guide](docs/TROUBLESHOOTING.md), `CONTRIBUTING.md`, `SECURITY.md`, issue and pull request templates.
- Dependabot keeps the Python packages, the GitHub Actions and the Docker base images up to date.
- The Docker image describes itself (title, description, license, links) on its GitHub package page.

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

[Unreleased]: https://github.com/mohammed-iris/scanarr/compare/v1.3.1...HEAD
[1.3.1]: https://github.com/mohammed-iris/scanarr/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/mohammed-iris/scanarr/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/mohammed-iris/scanarr/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/mohammed-iris/scanarr/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/mohammed-iris/scanarr/releases/tag/v1.0.0
