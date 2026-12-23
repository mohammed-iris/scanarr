# Security

## Reporting a problem

Please **don't** open a public issue for a security problem. Report it privately instead:
**[Security → Report a vulnerability](https://github.com/mohammed-iris/scanarr/security/advisories/new)** on this repository.

Say what you found, how to reproduce it, and which version. You'll get a reply within a week, and a fix is released as soon as it's ready. You'll be credited in the release notes unless you'd rather not be.

## Supported versions

Only the latest release gets security fixes. Updating is one click from inside Scanarr (Apps → **Update now**).

## How Scanarr keeps your setup safe

- **The setup wizard is the only container with the Docker socket** (it needs it to create the containers). It asks for a random login that's new every time it starts, and removes itself 2 minutes after a successful install, or after 60 minutes without use. The optional updater is the only other container that gets it, and only if you switch it on.
- **qBittorrent's web page gets no port of its own.** It's only reachable through Scanarr, behind Scanarr's login. qBittorrent opens only the torrent port.
- **One login for everything**, printed only in the container's own log. Changing the password logs everyone out.
- **Folders are checked before anything is created.** The wizard never creates a top-level folder, a missing drive or a system folder.
- **Fake releases are blocked.** Movie and TV torrents that contain programs (`.exe`, `.scr`, `.bat` ...) are deleted before they finish.
- **API keys are never written to the log.**

## Keep in mind

- Scanarr's login protects a web page, so treat it like any other: use a strong password (the wizard can generate one), and don't forward Scanarr's port (9797) to the internet. For access from outside your home, use a VPN such as Tailscale, installed as a separate app.
- `Config/stack/compose.yml` contains your login. Keep the Config folder private and out of shared folders.

## Behind a reverse proxy

Scanarr counts wrong passwords per visitor address. It believes an `X-Forwarded-For` header only from the addresses in `SCANARR_TRUSTED_PROXIES` (comma-separated, default `127.0.0.1`). Set it to your proxy's address, or everyone behind the proxy counts as one visitor.
