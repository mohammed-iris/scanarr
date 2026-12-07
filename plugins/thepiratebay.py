#VERSION: 5.01
#AUTHORS: Iris
#
# qBittorrent search plugin for The Pirate Bay, through its JSON API (apibay.org).
# Replaces older "thepiratebay" plugins that read the website, which break whenever the site changes.

import json
import urllib.request
from urllib.parse import quote, unquote, urlencode

import helpers  # noqa: F401  (imported so qBittorrent's proxy settings apply)
from novaprinter import prettyPrinter

TRACKERS = [
    'udp://tracker.opentrackr.org:1337/announce',
    'udp://open.stealth.si:80/announce',
    'udp://tracker.torrent.eu.org:451/announce',
    'udp://tracker.bittor.pw:1337/announce',
    'udp://public.popcorn-tracker.org:6969/announce',
    'udp://tracker.dler.org:6969/announce',
    'udp://exodus.desync.com:6969',
    'udp://opentracker.i2p.rocks:6969/announce',
]


class thepiratebay(object):
    url = 'https://thepiratebay.org'
    name = 'The Pirate Bay'
    api_bases = ['https://apibay.org']

    # qBittorrent category -> (Pirate Bay top category for the search, sub-categories to keep or None for all)
    supported_categories = {
        'all': ('0', None),
        'movies': ('200', {'201', '202', '207', '209', '211'}),
        'tv': ('200', {'205', '208', '212'}),
        'music': ('100', {'101', '104'}),
        'books': ('0', {'102', '601', '602'}),        # audio books, e-books, comics
        'pictures': ('0', {'503', '603', '604'}),
        'games': ('400', None),
        'software': ('300', None),
        'anime': ('200', None),
    }
    hide_xxx = False   # sub-categories 5xx; Scanarr lists and files these as Extras

    def _get(self, params):
        for base in self.api_bases:
            req = urllib.request.Request(
                '{}/q.php?{}'.format(base, urlencode(params)),
                headers={'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 (qBittorrent TPB plugin)'},
            )
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    return json.loads(resp.read().decode('utf-8'))
            except Exception:
                continue
        return []

    @staticmethod
    def _magnet(h, name):
        return 'magnet:?xt=urn:btih:{}&dn={}{}'.format(
            h, quote(name), ''.join('&tr=' + quote(t, safe='') for t in TRACKERS))

    def search(self, what, cat='all'):
        top, keep = self.supported_categories.get(cat, ('0', None))
        query = unquote(what).strip()
        if not query:
            return
        for r in self._get({'q': query, 'cat': top}):
            h = (r.get('info_hash') or '').strip()
            if not h or h.strip('0') == '':          # "No results returned" placeholder
                continue
            sub = str(r.get('category') or '')
            if self.hide_xxx and sub.startswith('5'):
                continue
            if keep and sub not in keep:
                continue
            name = r.get('name') or 'Unknown'
            prettyPrinter({
                'link': self._magnet(h, name),
                'name': name,
                'size': '{} B'.format(r.get('size') or -1),
                'seeds': r.get('seeders', -1),
                'leech': r.get('leechers', -1),
                'engine_url': self.url,
                # '#extras' marks the site's adult category (qBittorrent passes no category): Scanarr files it in Extras
                'desc_link': '{}/description.php?id={}{}'.format(self.url, r.get('id'), '#extras' if sub.startswith('5') else ''),
                'pub_date': int(r.get('added') or -1),
            })
