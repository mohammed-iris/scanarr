"""Identify a film or show from a messy name by asking databases instead of guessing with rules.

How it works:
1. The name is split into candidate titles (the parsed title, each segment, the first words).
2. Every source is searched with those candidates: TMDb (key), Wikidata (no key), TVmaze (TV, no key),
   OMDb (optional key).
3. Each result is scored: all words of its title must appear in the name, longer titles win over short
   ones, and year, original language and popularity break ties.
4. The best result is used only when it is clearly ahead; otherwise the item waits in Unsorted.

The file hash (OpenSubtitles) and your own corrections (memory) are checked before this, in processor.
"""
import logging
import math
import os
import re
import time

import httpx

from . import naming
from .version import __version__

log = logging.getLogger("scanarr.matcher")
UA = f"Scanarr/{__version__} (https://github.com/mohammed-iris/scanarr)"
STOP = {"the", "a", "an", "of", "and", "in", "on", "to", "de", "la", "le", "el", "der", "die", "das"}
ACCEPT = 1.0        # minimum score
MARGIN = 0.15       # how far ahead of the next different title the best one must be
ENOUGH = 1.35       # stop asking more sources/queries once a result scores this well
_CACHE = {}
_VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".ts", ".wmv", ".mpg", ".mpeg", ".webm"}
TTL = 7 * 86400


def _cached(key, fn):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    try:
        val = fn()
    except Exception as e:                 # a source being down never blocks planning
        log.info("%s lookup failed: %s", key[0], e)
        return []
    if len(_CACHE) > 3000:
        _CACHE.clear()
    _CACHE[key] = (time.time(), val)
    return val


def toks(s):
    return [t for t in re.findall(r"[^\W_]+", naming.fix_mojibake(str(s or "")).lower())]


def _year(s):
    m = re.match(r"\s*\+?(\d{4})", str(s or ""))
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- candidate titles
def queries(name, title=None, limit=8):
    stem = os.path.splitext(name)[0] if os.path.splitext(name)[1].lower() in _VIDEO else name
    out = []

    def add(q):
        q = re.sub(r"\s+", " ", str(q or "")).strip(" -–—|｜.,")
        if len(q) < 2 or naming.is_language_folder(q) or q.lower() in (x.lower() for x in out):
            return
        out.append(q)

    add(title)
    add(naming.parse(stem, "movie").get("title"))
    for seg in re.split(r"\s*[|｜]\s*|\s+[-–—]\s+|[\[\](){}]", stem):
        seg = naming._WEB_JUNK.sub(" ", seg)
        if re.search(r"[^\W\d_]", seg) and not re.search(r",|&|\band\b", seg):   # cast lists aren't titles
            add(naming.parse(seg, "movie").get("title"))
    first = toks(out[0]) if out else []
    for k in range(min(len(first) - 1, 4), 0, -1):          # 'Godfather Malayalam' -> 'Godfather'
        add(" ".join(first[:k]))
    return out[:limit]


def name_words(name):
    """Words that can belong to a title: video-site junk, technical tags and language names removed."""
    s = naming._WEB_JUNK.sub(" ", naming.fix_mojibake(name))
    return {t for t in toks(s) if not naming._JUNK.match(t) and not naming.is_language_folder(t)}


# ---------------------------------------------------------------- scoring
def score(c, words, first, year=None, lang=None):
    best = 0.0
    for t in (c.get("title"), c.get("original_title")):
        rt = [w for w in toks(t) if w not in STOP] or toks(t)
        if rt:
            cov = sum(w in words for w in rt) / len(rt)
            best = max(best, cov ** 2 + 0.04 * min(len(rt), 5) * cov)
    s = best
    if first and toks(c.get("title"))[:len(first)] == first:
        s += 0.1                                             # it's what the name starts with
    if year and c.get("year"):
        d = abs(int(c["year"]) - int(year))
        s += 0.3 if d == 0 else 0.15 if d == 1 else -0.1     # the year in a name can be wrong
    if lang and c.get("language"):
        s += 0.25 if c["language"].lower() == lang.lower() else -0.05
    s += min(math.log10(1 + (c.get("popularity") or 0)), 2) * 0.03
    return round(s, 3)


def identify(kind, name, sources, title=None, year=None, lang=None):
    """kind: 'movie' or 'tv'. Returns the best match (title, year, id, language, ... source, score) or None."""
    words = name_words(name)
    year = year or naming.parse(naming.web_title(name), "movie" if kind == "movie" else "episode").get("year")
    qs = queries(name, title)
    first = toks(qs[0])[:3] if qs else []
    seen, scored = set(), []
    done = False
    for q in qs:
        for src in sources:
            if done or not src.handles(kind):
                continue
            for c in src.search(kind, q, year):
                k = (src.name, c.get("id") or c.get("title"), c.get("year"))
                if k in seen:
                    continue
                seen.add(k)
                scored.append((score(c, words, first, year, lang), src.rank, {**c, "source": src.name}))
            done = bool(scored) and max(x for x, _, _ in scored) >= ENOUGH
        if done:
            break
    if not scored:
        return None
    scored.sort(key=lambda x: (-x[0], x[1]))
    top, _, best = scored[0]
    if top < ACCEPT:
        return None
    same = lambda c: (c.get("title") or "").lower() == (best.get("title") or "").lower() and c.get("year") == best.get("year")
    bt = set(toks(best.get("title")))
    inside = lambda c: set(toks(c.get("title"))) < bt          # 'Speaking' is part of 'Ramji Rao Speaking'
    rival = next((s for s, _, c in scored[1:] if not same(c) and not inside(c)), None)
    if rival is not None and top - rival < MARGIN:
        log.info("not sure: %s (%.2f) vs next (%.2f) for %s", best.get("title"), top, rival, name)
        return None
    for s, _, c in scored[1:]:                               # fill gaps (poster, TMDb id) from the same film elsewhere
        if same(c):
            for f in ("id", "tmdb_id", "poster", "plot", "original_title", "language"):
                if not best.get(f) and c.get(f):
                    best[f] = c[f]
    if best.get("tmdb_id") and best.get("source") != "tmdb":
        best["id"] = best["tmdb_id"]
    best["score"] = top
    return best


# ---------------------------------------------------------------- sources
class TMDbSource:
    name, rank = "tmdb", 0

    def __init__(self, tmdb):
        self.t = tmdb

    def handles(self, kind):
        return bool(self.t and self.t.key)

    def search(self, kind, q, year=None):
        return _cached(("tmdb", kind, q.lower(), year), lambda: self._search(kind, q, year))

    def _search(self, kind, q, year):
        if not hasattr(self.t, "_get"):                     # a client with only movie()/show(): one best result
            m = (self.t.show if kind == "tv" else self.t.movie)(q, year)
            return [{**m, "language": naming.language_name(m.get("language")) or m.get("language")}] if m else []
        path, ykey, tkey, okey, dkey = (("search/tv", "first_air_date_year", "name", "original_name", "first_air_date")
                                        if kind == "tv" else ("search/movie", "year", "title", "original_title", "release_date"))
        res = (self.t._get(path, {"query": q, ykey: year}) if year else []) + self.t._get(path, {"query": q})
        return [{"title": m.get(tkey), "original_title": m.get(okey), "year": _year(m.get(dkey)), "id": m.get("id"),
                 "language": naming.language_name(m.get("original_language")), "popularity": m.get("popularity"),
                 "plot": m.get("overview") or "",
                 "poster": "https://image.tmdb.org/t/p/w185" + m["poster_path"] if m.get("poster_path") else None}
                for m in res[:10]]


# Wikidata: film / TV classes and the languages Scanarr sorts by most often (QID -> name).
_FILM = {"Q11424", "Q24869", "Q506240", "Q202866", "Q1259759", "Q18011172", "Q20650540", "Q17517379", "Q226730"}
_SERIES = {"Q5398426", "Q1259759", "Q21191270", "Q526877", "Q63952888", "Q117467246"}
_WD_LANG = {"Q1860": "English", "Q36236": "Malayalam", "Q5885": "Tamil", "Q1568": "Hindi", "Q8097": "Telugu",
            "Q33673": "Kannada", "Q9610": "Bengali", "Q1571": "Marathi", "Q5137": "Gujarati", "Q58635": "Punjabi",
            "Q9176": "Korean", "Q5287": "Japanese", "Q7850": "Chinese", "Q9186": "Cantonese", "Q150": "French",
            "Q1321": "Spanish", "Q188": "German", "Q652": "Italian", "Q7737": "Russian", "Q5146": "Portuguese",
            "Q13955": "Arabic", "Q256": "Turkish", "Q9027": "Swedish", "Q9035": "Danish", "Q9043": "Norwegian",
            "Q1412": "Finnish", "Q7411": "Dutch", "Q809": "Polish", "Q9217": "Thai", "Q9199": "Vietnamese",
            "Q9168": "Persian", "Q1617": "Urdu", "Q9288": "Hebrew", "Q9067": "Hungarian", "Q36510": "Sinhala"}


class WikidataSource:
    """Free, no key. Good for regional cinema; also gives the TMDb id when Wikidata knows it."""
    name, rank = "wikidata", 1
    API = "https://www.wikidata.org/w/api.php"

    def handles(self, kind):
        return True

    def _get(self, params):
        for wait in (0, 2, 5):                              # Wikidata asks clients to slow down with 429
            time.sleep(wait)
            r = httpx.get(self.API, params={**params, "format": "json", "maxlag": 5},
                          headers={"User-Agent": UA}, timeout=15)
            if r.status_code != 429:
                break
        r.raise_for_status()
        return r.json()

    def search(self, kind, q, year=None):
        return _cached(("wikidata", kind, q.lower()), lambda: self._search(kind, q))

    def _search(self, kind, q):
        lang = "en" if re.search(r"[A-Za-z]", q) else "mul"
        hits = self._get({"action": "wbsearchentities", "search": q, "language": lang, "uselang": "en",
                          "type": "item", "limit": 8}).get("search") or []
        ids = [h["id"] for h in hits if h.get("id")]
        if not ids:
            return []
        ents = self._get({"action": "wbgetentities", "ids": "|".join(ids), "props": "claims|labels",
                          "languages": "en"}).get("entities") or {}
        return self.parse(kind, ids, ents)

    @staticmethod
    def parse(kind, ids, ents):
        classes = _SERIES if kind == "tv" else _FILM
        out = []
        for qid in ids:
            e = ents.get(qid) or {}
            cl = e.get("claims") or {}
            if not classes & set(_ids(cl, "P31")):
                continue
            dates = [_year(v.get("time")) for v in _vals(cl, "P577" if kind != "tv" else "P580")] or \
                    [_year(v.get("time")) for v in _vals(cl, "P577")]
            dates = [d for d in dates if d]
            orig = [v.get("text") for v in _vals(cl, "P1476") if isinstance(v, dict) and v.get("text")]
            langs = [_WD_LANG.get(x) for x in _ids(cl, "P364")]
            tm = [v for v in _vals(cl, "P4983" if kind == "tv" else "P4947") if isinstance(v, str)]
            out.append({"title": (e.get("labels") or {}).get("en", {}).get("value") or (orig[0] if orig else None),
                        "original_title": orig[0] if orig else None, "year": min(dates) if dates else None,
                        "language": next((x for x in langs if x), None),
                        "tmdb_id": int(tm[0]) if tm and tm[0].isdigit() else None, "id": None, "wikidata": qid})
        return [c for c in out if c["title"]]


def _vals(claims, prop):
    out = []
    for c in claims.get(prop) or []:
        v = (((c.get("mainsnak") or {}).get("datavalue") or {}).get("value"))
        if v is not None:
            out.append(v)
    return out


def _ids(claims, prop):
    return [v.get("id") for v in _vals(claims, prop) if isinstance(v, dict) and v.get("id")]


class TVmazeSource:
    """Free, no key. TV shows only."""
    name, rank = "tvmaze", 2

    def handles(self, kind):
        return kind == "tv"

    def search(self, kind, q, year=None):
        return _cached(("tvmaze", q.lower()), lambda: self._search(q))

    def _search(self, q):
        r = httpx.get("https://api.tvmaze.com/search/shows", params={"q": q}, headers={"User-Agent": UA}, timeout=15)
        r.raise_for_status()
        out = []
        for h in r.json()[:8]:
            s = h.get("show") or {}
            out.append({"title": s.get("name"), "year": _year(s.get("premiered")), "language": s.get("language"),
                        "popularity": (s.get("weight") or 0) / 2, "id": None, "tvmaze": s.get("id"),
                        "poster": ((s.get("image") or {}).get("medium"))})
        return [c for c in out if c["title"]]


class OMDbSource:
    """IMDb data. Optional free key (1,000 lookups a day)."""
    name, rank = "omdb", 3

    def __init__(self, key):
        self.key = (key or "").strip()

    def handles(self, kind):
        return bool(self.key)

    def _get(self, params):
        r = httpx.get("https://www.omdbapi.com/", params={**params, "apikey": self.key}, timeout=15)
        r.raise_for_status()
        return r.json()

    def search(self, kind, q, year=None):
        return _cached(("omdb", kind, q.lower()), lambda: self._search(kind, q))

    def _search(self, kind, q):
        hits = self._get({"s": q, "type": "series" if kind == "tv" else "movie"}).get("Search") or []
        out = []
        for h in hits[:4]:                                  # details give the language; keep within the daily limit
            d = self._get({"i": h.get("imdbID")})
            out.append({"title": d.get("Title") or h.get("Title"), "year": _year(d.get("Year") or h.get("Year")),
                        "language": (d.get("Language") or "").split(",")[0].strip() or None, "id": None,
                        "imdb": h.get("imdbID"), "plot": d.get("Plot") if d.get("Plot") != "N/A" else "",
                        "poster": d.get("Poster") if (d.get("Poster") or "").startswith("http") else None})
        return out


def sources(cfg, tmdb):
    """The sources this setup can use, best first."""
    out = [TMDbSource(tmdb)]
    look = cfg.get("lookup") or {}
    if look.get("wikidata", True):
        out.append(WikidataSource())
    if look.get("tvmaze", True):
        out.append(TVmazeSource())
    if look.get("omdb_key"):
        out.append(OMDbSource(look["omdb_key"]))
    return out
