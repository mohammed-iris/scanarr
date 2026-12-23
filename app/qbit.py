"""Minimal qBittorrent WebUI API v2 client."""
import httpx


class QBitError(Exception):
    pass


class QBit:
    def __init__(self, url, username="", password="", api_key="", timeout=20):
        self.base = url.rstrip("/")
        self.username, self.password = username, password
        headers = {"Referer": self.base}
        if api_key:  # qBittorrent 5.2+: stateless Bearer auth, no login round-trip
            headers["Authorization"] = f"Bearer {api_key}"
        self.c = httpx.Client(timeout=timeout, headers=headers)
        self._logged_in = bool(api_key)
        self.api_key = api_key

    def _send(self, method, path, **kw):
        """One request. No connection is a QBitError like any other, so every caller reports it the same way."""
        try:
            return self.c.request(method, f"{self.base}/api/v2/{path}", **kw)
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            raise QBitError(f"qBittorrent isn't reachable ({e.__class__.__name__}). Check Settings → Apps.") from e

    @classmethod
    def from_cfg(cls, q):
        return cls(q["url"], q.get("username", ""), q.get("password", ""), q.get("api_key", ""))

    def close(self):
        self.c.close()

    def login(self):
        r = self._send("POST", "auth/login", data={"username": self.username, "password": self.password})
        if r.status_code != 200 or r.text.strip() != "Ok.":
            raise QBitError(f"qBittorrent login failed ({r.status_code}: {r.text.strip()[:80]})")
        self._logged_in = True

    def _req(self, method, path, **kw):
        if not self._logged_in:
            self.login()
        r = self._send(method, path, **kw)
        if r.status_code in (401, 403):
            if self.api_key:
                raise QBitError("qBittorrent rejected the API key (needs qBittorrent 5.2+)")
            self.login()
            r = self._send(method, path, **kw)
        if r.status_code >= 400:
            raise QBitError(f"{path}: HTTP {r.status_code} {r.text[:120]}")
        return r

    def version(self):
        return self._req("GET", "app/version").text

    def ensure_category(self, name):
        try:
            self._req("POST", "torrents/createCategory", data={"category": name, "savePath": ""})
        except QBitError as e:
            if "409" not in str(e):
                raise

    def add(self, url, category, savepath=None, download_path=None, metadata_only=False, tags=None,
            torrent=None):
        """url: magnet/http link, or None with torrent=(filename, bytes) to upload a .torrent file."""
        self.ensure_category(category)
        data = {"category": category}
        if url:
            data["urls"] = url
        if metadata_only:  # fetch the file list, then stop (nothing is downloaded)
            data["stopCondition"] = "MetadataReceived"
        if tags:
            data["tags"] = tags
        if savepath:  # Scanarr decides the folder (manual mode for this torrent)
            data.update(savepath=savepath, autoTMM="false")
        if download_path:  # keep unfinished data in Temp (qBit 4.4+)
            data.update(useDownloadPath="true", downloadPath=download_path)
        files = {"torrents": (torrent[0], torrent[1], "application/x-bittorrent")} if torrent else None
        r = self._req("POST", "torrents/add", data=data, files=files)
        if r.text.strip().lower().startswith("fail"):
            raise QBitError("qBittorrent rejected the torrent")

    def completed(self, category):
        return self._req("GET", "torrents/info",
                         params={"filter": "completed", "category": category}).json()

    def list(self, categories=None):
        ts = self._req("GET", "torrents/info").json()
        return [t for t in ts if not categories or t.get("category") in categories]

    def preferences(self):
        return self._req("GET", "app/preferences").json()

    def set_preferences(self, prefs):
        import json
        self._req("POST", "app/setPreferences", data={"json": json.dumps(prefs)})

    def speed_limits_mode(self):
        """1 = alternative (slower) speed limits are on right now, 0 = normal limits."""
        return int(self._req("GET", "transfer/speedLimitsMode").text.strip() or 0)

    def toggle_speed_limits_mode(self):
        self._req("POST", "transfer/toggleSpeedLimitsMode")

    def free_space(self):
        """Free space qBit reports for its Default Save Path (it checks this itself anyway),
        so Scanarr never has to touch the HDD to know it."""
        st = self._req("GET", "sync/maindata", params={"rid": 0}).json().get("server_state") or {}
        return st.get("free_space_on_disk")

    def transfer(self):
        return self._req("GET", "transfer/info").json()

    def files(self, h):
        return self._req("GET", "torrents/files", params={"hash": h}).json()

    def add_tag(self, h, tag):
        self._req("POST", "torrents/addTags", data={"hashes": h, "tags": tag})

    def info(self, h):
        ts = self._req("GET", "torrents/info", params={"hashes": h}).json()
        return ts[0] if ts else None

    def file_prio(self, h, ids, prio):
        if ids:
            self._req("POST", "torrents/filePrio", data={"hash": h, "id": "|".join(map(str, ids)), "priority": prio})

    def set_category(self, h, cat):
        self.ensure_category(cat)
        self._req("POST", "torrents/setCategory", data={"hashes": h, "category": cat})

    def set_location(self, h, path):
        self._req("POST", "torrents/setLocation", data={"hashes": h, "location": path})

    # ---- search plugins (qBittorrent's own search; needs Python in the qBittorrent container)
    def search_start(self, pattern, category="all", plugins="enabled"):
        r = self._req("POST", "search/start", data={"pattern": pattern, "plugins": plugins, "category": category})
        return r.json()["id"]

    def search_status(self, sid):
        r = self._req("GET", "search/status", params={"id": sid})
        d = r.json()
        return d[0] if isinstance(d, list) and d else {}

    def search_results(self, sid, limit=500):
        return self._req("GET", "search/results", params={"id": sid, "limit": limit}).json()

    def search_delete(self, sid):
        try:
            self._req("POST", "search/stop", data={"id": sid})
        except QBitError:
            pass
        self._req("POST", "search/delete", data={"id": sid})

    def search_plugins(self):
        return self._req("GET", "search/plugins").json()

    def plugin_install(self, url):
        self._req("POST", "search/installPlugin", data={"sources": url})

    def plugin_uninstall(self, name):
        self._req("POST", "search/uninstallPlugin", data={"names": name})

    def plugin_enable(self, name, on):
        self._req("POST", "search/enablePlugin", data={"names": name, "enable": "true" if on else "false"})

    def plugins_update(self):
        self._req("POST", "search/updatePlugins")

    def set_paths(self, h, save=None, download=None):
        """Change where an unfinished torrent finishes (save) and where it downloads meanwhile (download),
        without moving anything now (qBittorrent 4.4+). Older versions: only the save path, via setLocation."""
        try:
            if download:
                self._req("POST", "torrents/setDownloadPath", data={"id": h, "path": download})
            if save:
                self._req("POST", "torrents/setSavePath", data={"id": h, "path": save})
        except QBitError as e:
            if "404" not in str(e):
                raise
            if save:
                self.set_location(h, save)

    def remove_tag(self, h, tag):
        self._req("POST", "torrents/removeTags", data={"hashes": h, "tags": tag})

    def control(self, action, hashes):
        """action: stop|start|recheck|reannounce. Falls back to v4 names (pause/resume)."""
        data = {"hashes": "|".join(hashes)}
        try:
            self._req("POST", f"torrents/{action}", data=data)
        except QBitError as e:
            legacy = {"stop": "pause", "start": "resume"}.get(action)
            if legacy and "404" in str(e):
                self._req("POST", f"torrents/{legacy}", data=data)
            else:
                raise

    def delete(self, h, delete_files=True):
        self._req("POST", "torrents/delete",
                  data={"hashes": h, "deleteFiles": "true" if delete_files else "false"})
