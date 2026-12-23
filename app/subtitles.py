"""OpenSubtitles.com REST API (v1) client + file hash."""
import os
import re
import time
import struct

import logging

import httpx

from .version import __version__

API = "https://api.opensubtitles.com/api/v1"
log = logging.getLogger("scanarr.subtitles")
UA = f"Scanarr v{__version__}"   # OpenSubtitles asks apps to send their real name and version


def os_hash(path):
    """OpenSubtitles hash: size + 64-bit sum of first and last 64 KiB."""
    chunk = 65536
    size = os.path.getsize(path)
    if size < chunk * 2:
        raise ValueError("file too small for OpenSubtitles hash")
    h = size
    with open(path, "rb") as f:
        for offset in (0, size - chunk):
            f.seek(offset)
            buf = f.read(chunk)
            for (v,) in struct.iter_unpack("<Q", buf):
                h = (h + v) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


_SESSIONS = {}   # (api key, username) -> {"token", "base", "ts", "quota", "quota_ts", "fail_until"}: log in rarely
TOKEN_TTL, QUOTA_TTL = 12 * 3600, 600
LIMIT_PAUSE = 3600      # after "daily download limit reached": no download attempts for this long, then one more try
LOGIN_PAUSE = 15 * 60   # after a rejected login: no new attempt for this long (OpenSubtitles rate-limits logins)


class LimitReached(RuntimeError):
    """OpenSubtitles' daily download limit is used up. Not an error: the subtitle is retried later."""


def limit_until(api_key, username="", password=""):
    """When downloads may be tried again (epoch seconds), or 0 when there's no limit in the way right now."""
    t = _SESSIONS.get((api_key, username, password), {}).get("limit_until", 0)
    return t if t > time.time() else 0


def _tokens(s):
    return {t for t in re.split(r"[^a-z0-9]+", s.lower()) if len(t) > 1}


class OpenSubtitles:
    def __init__(self, api_key, username="", password=""):
        self.key, self.user, self.pw = api_key, username, password
        self.base = API
        self.token = None
        self.c = httpx.Client(timeout=30, follow_redirects=True,
                              headers={"Api-Key": api_key, "User-Agent": UA,
                                       "Accept": "application/json"})

    @property
    def enabled(self):
        return bool(self.key)

    def close(self):
        self.c.close()

    def _session(self):
        return _SESSIONS.setdefault((self.key, self.user, self.pw), {})

    def login(self, force=False, fresh=False):
        """Log in at most every 12 h (OpenSubtitles limits logins), sharing the token across requests.
        A rejected login (or 429) pauses logins for LOGIN_PAUSE (or Retry-After): until then this returns
        without a token and downloads go without login (a smaller daily allowance). force: the Settings
        test - always tries, and raises if it fails. fresh: the token was refused - get a new one."""
        if not (self.user and self.pw):
            return
        sess = self._session()
        now = time.time()
        if not force and not fresh and sess.get("token") and now - sess["ts"] < TOKEN_TTL:
            self.token, self.base = sess["token"], sess["base"]
            return
        if not force and sess.get("fail_until", 0) > now:
            self.token = None
            return
        r = self.c.post(f"{API}/login", json={"username": self.user, "password": self.pw})
        if r.status_code in (400, 401, 403, 429):
            try:
                wait = int(r.headers.get("Retry-After") or 0)
            except ValueError:
                wait = 0
            sess.update(token=None, fail_until=now + max(LOGIN_PAUSE, wait))
            self.token = None
            if force:
                r.raise_for_status()
            log.warning("OpenSubtitles login rejected (HTTP %s): downloading without login for %d min",
                        r.status_code, max(LOGIN_PAUSE, wait) // 60)
            return
        r.raise_for_status()
        sess.pop("fail_until", None)
        d = r.json()
        self.token = d.get("token")
        if d.get("base_url"):
            self.base = f"https://{d['base_url']}/api/v1"
        sess.update(token=self.token, base=self.base, ts=time.time())

    def search(self, lang, path=None, query=None, year=None, season=None, episode=None, release=None,
               moviehash=None):
        params = {"languages": lang}
        if moviehash:  # stored earlier - no need to read the file (keeps the HDD asleep)
            params["moviehash"] = moviehash
        elif path:
            try:
                params["moviehash"] = os_hash(path)
            except (OSError, ValueError):
                pass
        if query:
            params["query"] = query.lower()
        if season is not None and episode is not None:
            params.update(type="episode", season_number=season, episode_number=episode)
        elif year:
            params.update(type="movie", year=year)
        # API wants alphabetically sorted params, otherwise it redirects
        r = self.c.get(f"{self.base}/subtitles", params=sorted(params.items()))
        r.raise_for_status()
        data = r.json().get("data") or []

        rel_tokens = _tokens(release or "")

        def score(s):
            a = s.get("attributes", {})
            names = " ".join([a.get("release") or ""] + [f.get("file_name") or "" for f in a.get("files", [])])
            overlap = len(rel_tokens & _tokens(names)) / (len(rel_tokens) or 1)
            return (bool(a.get("moviehash_match")), round(overlap, 1), not a.get("ai_translated"),
                    not a.get("machine_translated"), a.get("download_count") or 0)
        data = [s for s in data if s.get("attributes", {}).get("files")]
        return sorted(data, key=score, reverse=True)

    def identify(self, moviehash):
        """The exact film or episode for this file, from its hash: {title, year, tmdb_id, imdb, kind, season,
        episode} or None. Only results where OpenSubtitles confirms the hash count."""
        if not (self.key and moviehash):
            return None
        r = self.c.get(f"{self.base}/subtitles", params=sorted({"moviehash": moviehash, "moviehash_match": "only"}.items()))
        r.raise_for_status()
        for s in r.json().get("data") or []:
            a = s.get("attributes") or {}
            fd = a.get("feature_details") or {}
            if not a.get("moviehash_match") or not fd.get("title"):
                continue
            ep = fd.get("feature_type") == "Episode"
            return {"title": fd.get("parent_title") if ep and fd.get("parent_title") else fd.get("title"),
                    "year": fd.get("year"), "tmdb_id": fd.get("parent_tmdb_id") if ep else fd.get("tmdb_id"),
                    "imdb": fd.get("imdb_id"), "kind": "tv" if ep else "movie",
                    "season": fd.get("season_number"), "episode": fd.get("episode_number")}
        return None

    def download(self, file_id):
        if limit_until(self.key, self.user, self.pw):      # don't ask again while the limit is in the way
            raise LimitReached("OpenSubtitles daily download limit reached")
        if self.token is None and self.user:
            self.login()
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        r = self.c.post(f"{self.base}/download", json={"file_id": file_id}, headers=headers)
        if r.status_code == 401 and self.user and self.token:  # token expired early: log in again once
            self.login(fresh=True)
            r = self.c.post(f"{self.base}/download", json={"file_id": file_id},
                            headers={"Authorization": f"Bearer {self.token}"} if self.token else {})
        if r.status_code == 406:
            self._session().update(limit_until=time.time() + LIMIT_PAUSE, quota=0, quota_ts=time.time())
            raise LimitReached("OpenSubtitles daily download limit reached")
        r.raise_for_status()
        d = r.json()
        if d.get("remaining") is not None:
            self._session().update(quota=d["remaining"], quota_ts=time.time())
        link = d["link"]
        r = httpx.get(link, timeout=30, follow_redirects=True)
        if r.status_code >= 400:                # an error page must never be saved as a subtitle
            raise RuntimeError(f"OpenSubtitles couldn't send the file (HTTP {r.status_code})")
        if not r.content.strip():
            raise RuntimeError("OpenSubtitles sent an empty file")
        return r.content

    def quota(self):
        """Remaining downloads today (needs login). Cached for 10 minutes."""
        sess = self._session()
        if sess.get("quota_ts") and time.time() - sess["quota_ts"] < QUOTA_TTL:
            return sess.get("quota")
        if self.token is None and self.user:
            self.login()
        if not self.token:
            return None
        r = self.c.get(f"{self.base}/infos/user", headers={"Authorization": f"Bearer {self.token}"})
        r.raise_for_status()
        q = (r.json().get("data") or {}).get("remaining_downloads")
        sess.update(quota=q, quota_ts=time.time())
        return q

    def fetch(self, lang, video, dest_srt, moviehash=None, **kw):
        """Find the best subtitle for this exact file (hash + release name) and write it to dest_srt.
        Call it on the ORIGINAL downloaded file, before renaming. Returns description or None."""
        if limit_until(self.key, self.user, self.pw):      # searching would only find what can't be downloaded
            raise LimitReached("OpenSubtitles daily download limit reached")
        results = self.search(lang, path=video, moviehash=moviehash, **kw)
        if not results:
            return None
        best = results[0]["attributes"]
        content = self.download(best["files"][0]["file_id"])
        with open(dest_srt, "wb") as f:
            f.write(content)
        return f"{'hash match' if best.get('moviehash_match') else 'title match'}: {best.get('release', '')[:80]}"


def check_opensubtitles(api_key, username="", password=""):
    """Test the API key, and the login if given. Returns (status, message); status is ok / error / warn."""
    key = (api_key or "").strip()
    if not key:
        return "error", "No OpenSubtitles API key entered."
    o = OpenSubtitles(key, username or "", password or "")
    try:
        if not (username and password):
            r = o.c.get(f"{API}/infos/formats")
            if r.status_code == 200:
                return "ok", "API key works. Add your username and password for more downloads per day."
            return "error", f"OpenSubtitles rejected the API key (HTTP {r.status_code})."
        o.login(force=True)
        sess = o._session()
        sess.pop("quota_ts", None)  # fresh number, not the cached one
        q = o.quota()
        return "ok", f"API key and login work - {q if q is not None else '?'} downloads left today."
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        what = "username or password" if "/login" in str(e.request.url) and code in (400, 401) else "API key"
        hint = " Use your OpenSubtitles username, not your email." if what != "API key" and "@" in (username or "") else ""
        return "error", f"OpenSubtitles rejected the {what} (HTTP {code}).{hint}"
    except httpx.HTTPError as e:
        return "warn", f"Couldn't reach OpenSubtitles ({e.__class__.__name__}) - check the internet connection."
    except Exception as e:
        return "error", f"OpenSubtitles: {str(e)[:150]}"
    finally:
        o.close()
