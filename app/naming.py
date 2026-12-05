"""Release-name parsing and clean target names (Title (Year) / Show S01E01 - Episode Title)."""
import os
import time
import re

import httpx
from guessit import guessit

ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def fix_mojibake(s):
    """Repair UTF-8 text that was decoded as Latin-1 (e.g. 'Â¡Ya llega!')."""
    if any(c in s for c in "ÃÂâ"):
        try:
            return s.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return s


WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                *(f"LPT{i}" for i in range(1, 10))}


def clean(s):
    s = ILLEGAL.sub("", fix_mojibake(str(s)))
    s = re.sub(r"\s+", " ", s).strip().rstrip(". ") or "Unknown"
    return s + "_" if s.upper() in WIN_RESERVED else s


_LANGS = ("malayalam|tamil|telugu|hindi|kannada|bengali|marathi|punjabi|gujarati|english|korean|japanese|"
          "chinese|spanish|french|german|italian|arabic|turkish")
_WEB_JUNK = re.compile(
    r"\b(?:untitled list|(?:(?:" + _LANGS + r")\s+)?(?:super ?hit\s+|blockbuster\s+|comedy\s+|action\s+|romantic\s+)?"
    r"full\s+(?:hd\s+)?(?:movie|film|length)s?(?:\s+(?:hd|online))*|(?:" + _LANGS + r")\s+(?:movie|film)s?|"
    r"with\s+english\s+subtitles?|english\s+subtitles?|remastered|restored|\d{3,4}p|hd|4k)\b", re.I)
_WEB_HINT = re.compile(r"\s[|｜]\s|\bfull\s+(?:hd\s+)?(?:movie|film|length)\b|\buntitled list\b", re.I)
_SEP = re.compile(r"\s+[|｜]\s+")


def web_title(name):
    """Video-site names like 'Untitled List കിലുക്കം | Kilukkam | Mohanlal, Jagathi & Revathi | Full Movie':
    keep the segment that names the film (Latin script preferred, so TMDb can find it), drop the marketing words.
    Returns the name unchanged when it doesn't look like one."""
    stem, ext = os.path.splitext(name)
    if ext and len(ext) > 5:
        stem, ext = name, ""
    if not _WEB_HINT.search(stem) or re.search(r"(?i)\bS\d{1,2}E\d{1,3}\b", stem):
        return name
    segs = []
    for seg in _SEP.split(stem):
        seg = re.sub(r"\s+", " ", _WEB_JUNK.sub(" ", seg)).strip(" -–—|｜")
        if re.search(r"\w", seg) and not re.search(r",|&|\band\b", seg):   # cast lists aren't titles
            segs.append(seg)
    if not segs:
        return name
    latin = [x for x in segs if re.search(r"[A-Za-z]{2}", x)]
    title = (latin or segs)[0]
    year = re.findall(r"[(\[]((?:19|20)\d\d)[)\]]", stem)          # '(2000)' may sit in a dropped cast segment
    if year and year[-1] not in title:
        title += f" ({year[-1]})"
    return title + ext


def parse(name, kind=None):
    """kind: 'movie' or 'episode' hint (from the qBit category)."""
    opts = {"type": kind} if kind in ("movie", "episode") else {}
    name = web_title(name)
    g = guessit(name, opts)
    ep = g.get("episode")
    if isinstance(ep, int):
        ep = [ep]
    year = g.get("year")
    if isinstance(year, list):  # e.g. "(2015-2026)"
        year = year[0]
    season = g.get("season")
    if isinstance(season, list):
        season = season[0]
    return {
        "type": g.get("type"),
        "title": g.get("title"),
        "year": year,
        "season": season,
        "episodes": ep or [],
        "language": g.get("subtitle_language") or g.get("language"),
    }


_TMDB_CACHE = {}   # (kind, title, year) -> (timestamp, result); shared across cycles
TMDB_TTL = 7 * 86400


class TMDb:
    def __init__(self, key):
        self.key = (key or "").strip()

    def _cached(self, kind, title, year, fn):
        k = (kind, (title or "").lower(), year)
        hit = _TMDB_CACHE.get(k)
        if hit and time.time() - hit[0] < TMDB_TTL:
            return hit[1]
        val = fn()
        if len(_TMDB_CACHE) > 2000:
            _TMDB_CACHE.clear()
        _TMDB_CACHE[k] = (time.time(), val)
        return val

    def _get(self, path, params):
        return self._raw(path, params).get("results") or []

    def _raw(self, path, params):
        headers = {}
        params = dict(params)
        if len(self.key) > 40:  # v4 read access token
            headers["Authorization"] = f"Bearer {self.key}"
        else:
            params["api_key"] = self.key
        r = httpx.get(f"https://api.themoviedb.org/3/{path}", params=params,
                      headers=headers, timeout=15)
        r.raise_for_status()
        return r.json()

    def movie(self, title, year):
        if not self.key or not title:
            return None
        return self._cached("movie", title, year, lambda: self._movie(title, year))

    def _movie(self, title, year):
        params = {"query": title}
        if year:
            params["year"] = year
        res = self._get("search/movie", params)
        if not res and year:  # year in release name is sometimes off by one
            res = self._get("search/movie", {"query": title})
        if not res:
            return None
        m = res[0]
        y = (m.get("release_date") or "")[:4]
        return {"title": m.get("title") or title, "year": int(y) if y.isdigit() else year, "id": m.get("id"),
                "language": m.get("original_language"), "original_title": m.get("original_title"),
                "plot": m.get("overview") or "", "poster": "https://image.tmdb.org/t/p/w185" + m["poster_path"] if m.get("poster_path") else None}

    def candidates(self, kind, title, year=None):
        """Up to 6 TMDb results for 'Wrong match? Pick another'."""
        if not self.key or not title:
            return []
        path, ykey, tkey, dkey = (("search/tv", "first_air_date_year", "name", "first_air_date") if kind == "tv"
                                  else ("search/movie", "year", "title", "release_date"))
        res = self._get(path, {"query": title, **({ykey: year} if year else {})}) or self._get(path, {"query": title})
        out = []
        for m in res[:6]:
            y = (m.get(dkey) or "")[:4]
            out.append({"title": m.get(tkey) or title, "year": int(y) if y.isdigit() else None, "id": m.get("id"),
                        "language": m.get("original_language"), "poster": "https://image.tmdb.org/t/p/w185" + m["poster_path"] if m.get("poster_path") else None})
        return out

    def show(self, title, year):
        if not self.key or not title:
            return None
        return self._cached("tv", title, year, lambda: self._show(title, year))

    def _show(self, title, year):
        params = {"query": title}
        if year:
            params["first_air_date_year"] = year
        res = self._get("search/tv", params) or self._get("search/tv", {"query": title})
        if not res:
            return None
        r = res[0]
        y = (r.get("first_air_date") or "")[:4]
        m = r
        return {"title": r.get("name") or title, "id": r.get("id"), "language": r.get("original_language"),
                "original_title": r.get("original_name"), "plot": r.get("overview") or "",
                "year": int(y) if y.isdigit() else None, "poster": "https://image.tmdb.org/t/p/w185" + m["poster_path"] if m.get("poster_path") else None}

    def episode_titles(self, show_id, season):
        """{episode number: title} for one season. Placeholder titles like "Episode 5" are left out."""
        if not self.key or not show_id:
            return {}
        return self._cached("season", str(show_id), season, lambda: self._season(show_id, season))

    def _season(self, show_id, season):
        try:
            d = self._raw(f"tv/{show_id}/season/{season}", {})
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:   # season not on TMDb (yet)
                return {}
            raise
        out = {}
        for ep in d.get("episodes") or []:
            n, name = ep.get("episode_number"), (ep.get("name") or "").strip()
            if isinstance(n, int) and name and not _PLACEHOLDER.match(name):
                out[n] = name
        return out


_PLACEHOLDER = re.compile(r"^(episode|ep\.?|chapter)\s*\d+$", re.I)


def check_tmdb(key):
    """Test a TMDb key with a real search. Returns (status, message); status is ok / error / warn."""
    t = TMDb(key)
    if not t.key:
        return "error", "No TMDb key entered."
    try:
        res = t._get("search/movie", {"query": "Inception", "year": 2010})
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        return "error", ("TMDb rejected the key." if code in (401, 403) else f"TMDb answered HTTP {code}.")
    except httpx.HTTPError as e:
        return "warn", f"Couldn't reach TMDb ({e.__class__.__name__}) - check the internet connection."
    if not res:
        return "warn", "Key accepted, but the test search found nothing."
    m = res[0]
    return "ok", f"Key works - test search found \"{m.get('title')} ({(m.get('release_date') or '')[:4]})\"."


def movie_name(title, year):
    t = clean(title)
    return f"{t} ({year})" if year else t


def episode_name(show, season, episodes, titles=None):
    """"Show S01E01 - Pilot". titles: {episode number: title}; left out when unknown.
    Two-part episodes: "Show S01E01E02 - Part One + Part Two" (one title when both are the same)."""
    eps = "".join(f"E{e:02d}" for e in episodes)
    base = f"{clean(show)} S{season:02d}{eps}"
    names = list(dict.fromkeys(t for t in ((titles or {}).get(e) for e in episodes) if t))
    if not names:
        return base
    t = ILLEGAL.sub("", fix_mojibake(" + ".join(names)))
    t = re.sub(r"\s+", " ", t).strip().rstrip(". ")
    if len(t) > 80:   # keep paths well under Windows/SMB limits
        t = t[:80].rsplit(" ", 1)[0].rstrip(" ,;-+")
    return f"{base} - {t}" if t else base


def movie_target(root, title, year, ext, folders=True):
    base = movie_name(title, year)
    return os.path.join(root, base, base + ext) if folders else os.path.join(root, base + ext)


def episode_target(root, show, season, episodes, ext, titles=None):
    return os.path.join(root, clean(show), f"Season {season:02d}",
                        episode_name(show, season, episodes, titles) + ext)


# ---------------------------------------------------------------- tidy names (no database needed)
# Release names put the title first and the technical tags after, so everything from the first
# technical tag on is dropped: "Studio.2023.Some.Title.XXX.1080p.HEVC.x265.PRT[XvX]" -> "Studio - Some Title (2023)".
_JUNK = re.compile(
    r"^(?:\d{3,4}[pi]|4k|8k|uhd|fhd|hd|sd|hq|x26[45]|h ?26[45]|hevc|avc|av1|xvid|divx|vp9|10 ?bit|8bit|hdr(?:10)?\+?|dv|"
    r"web(?:[ -]?(?:dl|rip))?|bluray|blu ray|brrip|bdrip|bdremux|remux|dvdrip|dvd|hdtv|hdrip|camrip|"
    r"mp4|mkv|avi|wmv|aac|ac3|eac3|dts|ddp?\d?|flac|mp3|atmos|xxx|repack|proper|internal|multi|subbed)$", re.I)
_DATE_YMD = re.compile(r"^(\d{2}|\d{4}) (\d{2}) (\d{2})$")


def _valid_date(y, m, d):
    y = int(y) if len(y) == 4 else 2000 + int(y)
    if 1990 <= y <= time.localtime().tm_year + 1 and 1 <= int(m) <= 12 and 1 <= int(d) <= 31:
        return f"{y}-{m}-{d}"
    return None


def tidy(name):
    """Readable name without format tags: 'Studio - Title (2023)', 'Studio - Title (2026-06-23)' or 'Title (2023)'."""
    return tidy_parts(name)[1]


def tidy_parts(name):
    """(studio or "", readable name) - the studio is used for Extras/<Studio>/ folders."""
    s = fix_mojibake(str(name or ""))
    studio = ""
    m = re.match(r"^\s*\[([^\]]+)\]\s*", s)              # "[Studio] Title" - a leading bracket is the studio
    if m and not _JUNK.match(m.group(1).strip()) and not re.fullmatch(r"[A-Z0-9]{2,6}", m.group(1).strip()):
        studio = m.group(1).strip()
        s = s[m.end():]
    s = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", s)           # other [tags] / {tags}
    s = re.sub(r"\((?![12]\d{3}\))[^)]*\)", " ", s)      # (site.com) etc, but keep (2023)
    s = s.replace("(", " ").replace(")", " ")
    s = re.sub(r"(?<!\d)(?<!\d\.)(\d{2}|\d{4})\.(\d{2})\.(\d{2})(?!\d)(?!\.\d)", r" \1 \2 \3 ", s)   # 24.11.05 dates
    s = re.sub(r"(?<!\d)\.|\.(?!\d)|_+", " ", s)          # dots -> spaces, but keep versions like 24.04
    s = re.sub(r"\s+-\s+|\s+-|-\s+", " - ", s)
    words = s.split()
    out = []
    for w in words:                                      # stop at the first technical tag
        if _JUNK.match(w.strip("-")) or re.fullmatch(r"(?:x26[45]|hevc)-\w+", w, re.I):
            break
        out.append(w)
    while out and out[-1] in ("-", "XX", "X"):            # leftovers like a cut-off "XX"
        out.pop()
    # find a date (YY MM DD / YYYY MM DD) or a year
    date, pos, span = None, None, 0
    for i in range(len(out)):
        if i + 2 < len(out) and all(re.fullmatch(r"\d{2}", t) for t in out[i + 1:i + 3]) and re.fullmatch(r"\d{2}|\d{4}", out[i]):
            d = _valid_date(out[i], out[i + 1], out[i + 2])
            if d:
                date, pos, span = d, i, 3
                break
        if re.fullmatch(r"(19|20)\d{2}", out[i]) and 1990 <= int(out[i]) <= time.localtime().tm_year + 1:
            date, pos, span = out[i], i, 1
            break
    if pos is not None:
        before = out[:pos]
        while before and before[-1] == "-":
            before.pop()
        after = [w for w in out[pos + span:] if w != "-"]
        if after and 1 <= len(before) <= 2 and "-" not in before and not studio:   # "Studio 2023 Title"
            studio, title = " ".join(before), " ".join(after)
        else:                                            # "Title 2023" / "[Studio] 2023 Title"
            title = " ".join(before + after) if not before or not after else " ".join(before) + " - " + " ".join(after)
    else:
        title = " ".join(w for w in out)
        title = re.sub(r"^\s*-\s*|\s*-\s*$", "", title)
    dedup = []
    for w in title.split():                              # "Talk Talk" -> "Talk"
        if not dedup or dedup[-1].lower() != w.lower():
            dedup.append(w)
    title = " ".join(dedup).strip(" -")
    if not title:
        title, studio = studio, ""
    full = f"{studio} - {title}" if studio and title else title
    return (clean(studio) if studio else ""), clean(f"{full} ({date})" if date and full else (full or name))


# ---------------------------------------------------------------- languages (for Movies/<Language>/...)
LANGUAGES = {
    "en": "English", "ml": "Malayalam", "ta": "Tamil", "hi": "Hindi", "te": "Telugu", "kn": "Kannada",
    "bn": "Bengali", "mr": "Marathi", "gu": "Gujarati", "pa": "Punjabi", "or": "Odia", "as": "Assamese",
    "ur": "Urdu", "sa": "Sanskrit", "si": "Sinhala", "ne": "Nepali", "ar": "Arabic", "fa": "Persian",
    "he": "Hebrew", "tr": "Turkish", "ku": "Kurdish", "fr": "French", "de": "German", "es": "Spanish",
    "pt": "Portuguese", "it": "Italian", "nl": "Dutch", "sv": "Swedish", "no": "Norwegian", "nb": "Norwegian",
    "da": "Danish", "fi": "Finnish", "is": "Icelandic", "pl": "Polish", "cs": "Czech", "sk": "Slovak",
    "hu": "Hungarian", "ro": "Romanian", "bg": "Bulgarian", "el": "Greek", "ru": "Russian", "uk": "Ukrainian",
    "sr": "Serbian", "hr": "Croatian", "bs": "Bosnian", "sl": "Slovenian", "et": "Estonian", "lv": "Latvian",
    "lt": "Lithuanian", "ka": "Georgian", "hy": "Armenian", "zh": "Chinese", "cn": "Cantonese", "ja": "Japanese",
    "ko": "Korean", "th": "Thai", "vi": "Vietnamese", "id": "Indonesian", "ms": "Malay", "tl": "Filipino",
    "km": "Khmer", "my": "Burmese", "mn": "Mongolian", "kk": "Kazakh", "uz": "Uzbek", "sw": "Swahili",
    "am": "Amharic", "yo": "Yoruba", "zu": "Zulu", "af": "Afrikaans", "ga": "Irish", "cy": "Welsh",
    "la": "Latin", "eu": "Basque", "ca": "Catalan", "gl": "Galician", "sq": "Albanian", "mk": "Macedonian",
}
_LANG_NAMES = {v.lower(): v for v in LANGUAGES.values()}


def language_name(code):
    """'ml' -> 'Malayalam'. None for unknown, 'xx' (no language) and the like."""
    return LANGUAGES.get((code or "").lower().strip()) if code else None


def is_language_folder(name):
    return (name or "").lower() in _LANG_NAMES


def language_from_release(name):
    """Fallback when TMDb can't tell: a language named in the release, e.g. 'Film.2019.Malayalam.1080p'."""
    for w in re.split(r"[\W_]+", name or ""):
        if len(w) > 3 and w.lower() in _LANG_NAMES:
            return _LANG_NAMES[w.lower()]
    return None


# ---------------------------------------------------------------- Scanarr's .nfo files (read by Jellyfin/Kodi)
NFO_MARK = "<!-- written by Scanarr -->"


def _x(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")) if s is not None else ""


def movie_nfo(info):
    """Minimal Kodi/Jellyfin movie .nfo: with the TMDb id Jellyfin fetches the rest (poster, cast...) itself."""
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', NFO_MARK, "<movie>",
             f"  <title>{_x(info.get('title'))}</title>"]
    if info.get("original_title") and info.get("original_title") != info.get("title"):
        lines.append(f"  <originaltitle>{_x(info['original_title'])}</originaltitle>")
    if info.get("year"):
        lines.append(f"  <year>{_x(info['year'])}</year>")
    if info.get("plot"):
        lines.append(f"  <plot>{_x(info['plot'])}</plot>")
    if info.get("tmdb_id"):
        lines.append(f'  <uniqueid type="tmdb" default="true">{_x(info["tmdb_id"])}</uniqueid>')
        lines.append(f"  <tmdbid>{_x(info['tmdb_id'])}</tmdbid>")
    for t in info.get("tags") or []:
        lines.append(f"  <tag>{_x(t)}</tag>")
    if info.get("source"):
        lines.append(f"  <source>{_x(info['source'])}</source>")
    if info.get("release"):          # the name it arrived with: for later TMDb/subtitle searches, and a record
        lines.append(f"  <originalfilename>{_x(info['release'])}</originalfilename>")
    lines.append("</movie>")
    return "\n".join(lines) + "\n"


def tvshow_nfo(info):
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', NFO_MARK, "<tvshow>",
             f"  <title>{_x(info.get('title'))}</title>"]
    if info.get("original_title") and info.get("original_title") != info.get("title"):
        lines.append(f"  <originaltitle>{_x(info['original_title'])}</originaltitle>")
    if info.get("year"):
        lines.append(f"  <year>{_x(info['year'])}</year>")
    if info.get("plot"):
        lines.append(f"  <plot>{_x(info['plot'])}</plot>")
    if info.get("tmdb_id"):
        lines.append(f'  <uniqueid type="tmdb" default="true">{_x(info["tmdb_id"])}</uniqueid>')
    for t in info.get("tags") or []:
        lines.append(f"  <tag>{_x(t)}</tag>")
    lines.append("</tvshow>")
    return "\n".join(lines) + "\n"


def is_scanarr_nfo(path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return NFO_MARK in f.read(400)
    except OSError:
        return False


# ---------------------------------------------------------------- NSFW (adult) detection
# Indexers often file adult releases under "Movies". These signs move them to Extras whatever the category,
# so they can never end up in Movies or TV (where Jellyfin would show them).
NSFW_STUDIOS = {
    "mylf", "mylflabs", "brazzers", "bangbros", "realitykings", "naughtyamerica", "blacked", "blackedraw", "tushy",
    "tushyraw", "evilangel", "julesjordan", "teamskeet", "familystrokes",
    "sislovesme", "dadcrush", "pervmom", "momswap", "shoplyfter", "teenpies", "exxxtrasmall", "nubiles", "nubilesporn",
    "momsteachsex", "stepsiblingscaught", "pornpros", "puremature", "castingcouchx", "fakehub",
    "faketaxi", "fakeagent", "publicagent", "digitalplayground", "twistys", "mofos", "letsdoeit",
    "21sextury", "21naturals", "ddfnetwork", "playboyplus", "metart", "x-art", "xart",
    "sexart", "joymii", "nfbusty", "newsensations", "manyvids", "onlyfans", "fansly", "clips4sale",
    "pornhub", "xvideos", "spankbang", "adulttime", "girlsway", "puretaboo", "bellesa", "povd",
    "tiny4k", "castingcouch-x", "dorcel", "marcdorcel", "analvids", "legalporno",
    "tonightsgirlfriend", "mommysgirl", "girlsdoporn", "wankzvr", "vrbangers", "badoinkvr", "naughtyamericavr",
}
_NSFW_WORDS = re.compile(r"(?:^|[ ._\-\[\(])(?:xxx|porn|onlyfans|fansly|manyvids|siterip|clips4sale)(?:$|[ ._\-\]\)])", re.I)
_SCENE_DATE = re.compile(r"^\[?([A-Za-z][A-Za-z0-9\-]{2,30})\]?[ ._-]+(\d{2})[ ._-](\d{2})[ ._-](\d{2})[ ._-]+[A-Za-z]")


def looks_nsfw(name):
    """True when a release name looks adult: an 'XXX' (or similar) tag, a known adult studio first, or the
    adult scene pattern 'Studio.24.11.30.Performer.Name' (two-digit year; TV daily shows use four)."""
    s = fix_mojibake(str(name or ""))
    base = os.path.basename(s.replace("\\", "/").rstrip("/")) or s
    if _NSFW_WORDS.search(base):
        return True
    first = re.split(r"[ ._\-\[\]\(\)]+", base.strip(" ._-[("))[0].lower() if base.strip() else ""
    if (first in NSFW_STUDIOS or first.replace("-", "") in NSFW_STUDIOS) and not re.search(r"S\d{1,2}E\d{1,3}", base, re.I):
        return True             # a studio name first - unless it reads like a TV episode
    m = _SCENE_DATE.match(base)
    return bool(m and 1 <= int(m.group(3)) <= 12 and 1 <= int(m.group(4)) <= 31)


def studio_key(name):
    """'studio:mylflabs' - the first word of a release name, how 'Learned names' recognises a studio."""
    base = os.path.basename(str(name or "").replace("\\", "/").rstrip("/"))
    m = re.match(r"^\s*\[([^\]]+)\]", base)
    first = m.group(1) if m else (re.split(r"[ ._\-\[\]\(\)]+", base.strip(" ._-[("))[0] if base.strip() else "")
    first = re.sub(r"[^a-z0-9]", "", first.lower())
    if len(first) < 3 or first.isdigit() or first in _COMMON_FIRST:
        return None
    return f"studio:{first}"


_COMMON_FIRST = {"the", "and", "for", "les", "los", "las", "der", "die", "das", "une", "una", "new", "old", "big", "all",
                 "how", "why", "who", "what", "when", "where", "this", "that", "one", "two", "my", "our", "your", "best",
                 "top", "full", "movie", "film", "season", "complete", "official"}


def title_key(name):
    """'title:kumbalangi nights' - the title as read from a release name (for remembered matches)."""
    try:
        t = guessit(web_title(str(name or ""))).get("title") or ""
    except Exception:
        t = ""
    t = re.sub(r"[^a-z0-9 ]", "", fix_mojibake(str(t)).lower()).strip()
    t = re.sub(r"\s+", " ", t)
    return f"title:{t}" if t else None
