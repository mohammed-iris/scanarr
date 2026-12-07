# Contributing

Thanks for wanting to help! Bug reports, ideas and pull requests are all welcome.

- **Found a bug or have an idea?** [Open an issue](https://github.com/mohammed-iris/scanarr/issues/new/choose); the form asks for what's needed.
- **Security problem?** Report it privately, see [SECURITY.md](SECURITY.md).

## Running it locally

You need Python 3.12 (3.11+ works) and, for the setup wizard, Docker.

```
git clone https://github.com/mohammed-iris/scanarr
cd scanarr
pip install -r requirements.txt pytest pyyaml pyflakes

CONFIG_DIR=./config python -m app serve      # Scanarr on http://localhost:9797
python -m app setup                           # setup wizard on http://localhost:9700 (needs Docker)
```

Scanarr's login is printed in the terminal when it starts. Point it at a qBittorrent (with Python, for search plugins) in Settings, and use two local folders as Temp and Collection for testing.

## Before you open a pull request

```
python -m pyflakes app
python -m pytest -q
```

Both run automatically on every pull request too.

- **Add a test** for a fix or a new feature (`tests/`); tests use fake qBittorrent / Docker responses, so they run in seconds without any of them installed.
- **Follow the [design principles](docs/DESIGN-PRINCIPLES.md)**, including the copy checklist.
- **Keep the HDD asleep.** Nothing should read Collection unless a download just finished, the user asked for it, or it's housekeeping time.
- **Think of every device.** Paths can be Windows (`C:\...`), Mac (`/Users/...`) or NAS / Linux (`/volume1/...`).
- **Keep the interface quiet.** Short labels, minimal helper text, works on a phone.
- **Note user-facing changes** in `CHANGELOG.md` under *Unreleased*.

## Project layout

```
app/
  main.py         Scanarr's web server and API
  processor.py    what happens after a download: checks, renaming, subtitles, housekeeping
  naming.py       clean names (TMDb lookups, guessit)
  setup_app.py    the setup wizard
  stack.py        the compose file the wizard writes
  static/         the web pages (index.html = Scanarr, setup.html = wizard)
plugins/          Scanarr's qBittorrent search plugins (Knaben, The Pirate Bay, YTS)
android/          the Android app (a small web-view wrapper)
tests/            pytest tests
docs/             extra documentation
```

## Releasing (maintainer)

1. Set the version in `app/version.py` and move the *Unreleased* notes in `CHANGELOG.md` under that version.
2. Create a release on GitHub with the tag `v<version>` (for example `v1.3.2`) on `main`.

The release workflow checks that the tag matches `app/version.py`, runs the tests, publishes the Docker image (`ghcr.io/mohammed-iris/scanarr:<version>` and `:latest`) and attaches the Android app to the release.

### Android signing key

Create the key once so app updates install over the previous version:

```bash
keytool -genkeypair -keystore scanarr.jks -alias scanarr -keyalg RSA -keysize 2048 -validity 10000
```

Add these repository secrets (Settings → Secrets and variables → Actions): `ANDROID_KEYSTORE_B64` (`base64 -w0 scanarr.jks`), `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` (`scanarr`) and `ANDROID_KEY_PASSWORD`. Keep `scanarr.jks` safe. Without the secrets, the APK is signed with a temporary key.

## License

By contributing you agree that your work is published under the project's [MIT License](LICENSE).
