"""Adding torrents by hand: a .torrent file or a magnet link (from the Add dialog, the phone app,
the Android Share menu or a browser's magnet handler). Reads the name, size and files so the
type can be guessed and the free-space check works like it does for search results."""
import base64
import hashlib
import os
import re
from urllib.parse import parse_qs, unquote_plus, urlsplit

from . import indexers, naming, processor

MAX_TORRENT_BYTES = 10 * 1024 * 1024
MAGNET = re.compile(r"magnet:\?[^\s\"'<>]+", re.I)
TORRENT_URL = re.compile(r"https?://[^\s\"'<>]+", re.I)

AUDIO_EXT = {".mp3", ".flac", ".m4a", ".m4b", ".aac", ".ogg", ".opus", ".wav", ".ape", ".alac", ".wma", ".dsf"}
BOOK_EXT = {".epub", ".mobi", ".azw", ".azw3", ".pdf", ".cbz", ".cbr", ".djvu", ".fb2", ".lit"}
SOFTWARE_EXT = {".exe", ".msi", ".dmg", ".pkg", ".apk", ".deb", ".rpm", ".appimage"}


class BadTorrent(ValueError):
    pass


def bdecode(data):
    """Minimal bencode decoder (dicts, lists, ints, byte strings). Returns (value, info_slice)
    where info_slice is the raw bytes of the top-level 'info' dict (for the info hash)."""
    info_span = {}

    def dec(i, depth=0):
        if depth > 64:
            raise BadTorrent("torrent file nested too deeply")
        c = data[i:i + 1]
        if c == b"i":
            j = data.index(b"e", i)
            return int(data[i + 1:j]), j + 1
        if c == b"l":
            i, out = i + 1, []
            while data[i:i + 1] != b"e":
                v, i = dec(i, depth + 1)
                out.append(v)
            return out, i + 1
        if c == b"d":
            i, out = i + 1, {}
            while data[i:i + 1] != b"e":
                k, i = dec(i, depth + 1)
                start = i
                v, i = dec(i, depth + 1)
                if depth == 0 and k == b"info":
                    info_span["s"] = (start, i)
                out[k] = v
            return out, i + 1
        if c.isdigit():
            j = data.index(b":", i)
            n = int(data[i:j])
            if n < 0 or j + 1 + n > len(data):
                raise BadTorrent("torrent file is cut off")
            return data[j + 1:j + 1 + n], j + 1 + n
        raise BadTorrent("not a torrent file")

    try:
        val, _ = dec(0)
    except (ValueError, IndexError) as e:
        raise BadTorrent(str(e) if isinstance(e, BadTorrent) else "not a valid torrent file")
    s = info_span.get("s")
    return val, (data[s[0]:s[1]] if s else None)


def _txt(b):
    return b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b or "")


def read_torrent(data):
    """-> {"name", "size", "files": [{"name", "size"}], "infohash"} from .torrent bytes."""
    if not data:
        raise BadTorrent("empty file")
    if len(data) > MAX_TORRENT_BYTES:
        raise BadTorrent("file too big for a .torrent")
    meta, raw_info = bdecode(data)
    info = meta.get(b"info") if isinstance(meta, dict) else None
    if not isinstance(info, dict):
        raise BadTorrent("not a torrent file (no info section)")
    name = _txt(info.get(b"name.utf-8") or info.get(b"name")) or "torrent"
    files = []
    if isinstance(info.get(b"files"), list):
        for f in info[b"files"]:
            path = f.get(b"path.utf-8") or f.get(b"path") or []
            files.append({"name": "/".join([name] + [_txt(p) for p in path]), "size": int(f.get(b"length") or 0)})
    elif isinstance(info.get(b"file tree"), dict):  # BitTorrent v2-only torrents
        def walk(tree, prefix):
            for k, v in tree.items():
                if k == b"" and isinstance(v, dict):
                    files.append({"name": prefix, "size": int(v.get(b"length") or 0)})
                elif isinstance(v, dict):
                    walk(v, f"{prefix}/{_txt(k)}" if prefix else _txt(k))
        walk(info[b"file tree"], name)
    else:
        files.append({"name": name, "size": int(info.get(b"length") or 0)})
    return {"name": name, "size": sum(f["size"] for f in files), "files": files,
            "infohash": hashlib.sha1(raw_info).hexdigest() if raw_info else None}


def read_magnet(link):
    """-> {"name", "size", "files": [], "infohash"} from a magnet link (name/size only if it carries them)."""
    if not link.lower().startswith("magnet:?"):
        raise BadTorrent("not a magnet link")
    q = parse_qs(urlsplit(link).query)
    h = None
    for xt in q.get("xt", []):
        m = re.match(r"urn:btih:([a-z0-9]+)$", xt, re.I)
        if m:
            v = m.group(1)
            if len(v) == 40:
                h = v.lower()
            elif len(v) == 32:
                try:
                    h = base64.b32decode(v.upper()).hex()
                except ValueError:
                    raise BadTorrent("magnet link has a damaged info hash") from None
    if not h and not any(x.startswith("urn:btmh:") for x in q.get("xt", [])):
        raise BadTorrent("magnet link has no info hash")
    name = unquote_plus(q.get("dn", [""])[0]) or (h or "magnet link")
    try:
        size = int(q.get("xl", ["0"])[0])
    except ValueError:
        size = 0
    return {"name": name, "size": size, "files": [], "infohash": h}


def guess_kind(name, files=()):
    """Type for a torrent added by hand: from its files when known (by size), else from its name."""
    by_ext = {}
    for f in files:
        ext = os.path.splitext(f["name"])[1].lower()
        k = ("video" if ext in processor.VIDEO_EXT else "audio" if ext in AUDIO_EXT else
             "books" if ext in BOOK_EXT else "software" if ext in SOFTWARE_EXT else None)
        if k:
            by_ext[k] = by_ext.get(k, 0) + f["size"]
    top = max(by_ext, key=by_ext.get) if by_ext else None
    if top and top != "video":
        return top
    if top == "video":
        return processor.external_kind({"name": name}, [f for f in files if processor.is_video(f["name"])]
                                       or [{"name": name, "size": processor.MIN_VIDEO}])
    kind = indexers.guess_kind(name, "Other")
    if kind == "other":
        p = naming.parse(name)
        if p.get("type") == "movie" and p.get("year") and p.get("title"):
            return "movies"
        if p.get("type") == "episode" and p.get("season") is not None:
            return "tv"
    return kind


def find_link(*texts):
    """First magnet link (or else http(s) link) in shared text - Android's Share sends a mix of title/text/url."""
    for t in texts:
        m = MAGNET.search(t or "")
        if m:
            return m.group(0)
    for t in texts:
        m = TORRENT_URL.search(t or "")
        if m:
            return m.group(0)
    for t in texts:                     # e.g. a YouTube link shared from the phone: the Add box sends it to YouTube
        m = re.search(r"https?://[^\s<>\"']+", t or "")
        if m:
            return m.group(0)
    return None
