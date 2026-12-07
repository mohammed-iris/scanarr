#VERSION: 1.00
#AUTHORS: Iris
#
# qBittorrent search plugin for YTS (movies only, small high-quality encodes).
# Uses the YTS JSON API. YTS changes its address often, so every known address is tried in order
# and the first one that answers is remembered for the rest of the search.

import json
import urllib.request
from urllib.parse import quote, unquote, urlencode

import helpers  # noqa: F401  (imported so qBittorrent's proxy settings apply)
from novaprinter import prettyPrinter

TRACKERS = [
    'udp://open.demonii.com:1337/announce',
    'udp://tracker.openbittorrent.com:80',
    'udp://tracker.coppersurfer.tk:6969',
    'udp://glotorrents.pw:6969/announce',
    'udp://tracker.opentrackr.org:1337/announce',
    'udp://torrent.gresille.org:80/announce',
    'udp://p4p.arenabg.com:1337',
    'udp://tracker.leechers-paradise.org:6969',
]


class yts(object):
    url = 'https://yts.pw'
    name = 'YTS'
    supported_categories = {'all': '', 'movies': ''}

    # newest first; the first one that answers wins
    api_bases = [
        'https://movies-api.accel.li',
        'https://yts.pw',
        'https://yts.am',
        'https://yts.mx',
    ]
    max_results = 50

    def _get(self, base, params):
        req = urllib.request.Request(
            '{}/api/v2/list_movies.json?{}'.format(base, urlencode(params)),
            headers={'Accept': 'application/json', 'User-Agent': 'Mozilla/5.0 (qBittorrent YTS plugin)'},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        if data.get('status') != 'ok':
            raise ValueError(data.get('status_message') or 'YTS answered with an error')
        return data.get('data') or {}

    def _movies(self, query):
        params = {'query_term': query, 'limit': self.max_results, 'sort_by': 'seeds'}
        for base in self.api_bases:
            try:
                return self._get(base, params).get('movies') or []
            except Exception:
                continue    # next address
        return []

    @staticmethod
    def _magnet(h, name):
        return 'magnet:?xt=urn:btih:{}&dn={}{}'.format(
            h, quote(name), ''.join('&tr=' + quote(t, safe='') for t in TRACKERS))

    def search(self, what, cat='all'):
        if cat not in self.supported_categories:
            return
        query = unquote(what).strip()
        if not query:
            return
        for m in self._movies(query):
            title = m.get('title_long') or m.get('title') or 'Unknown'
            for t in m.get('torrents') or []:
                h = t.get('hash')
                if not h:
                    continue
                parts = [title, t.get('quality'), t.get('video_codec'), (t.get('type') or '').upper() or None,
                         t.get('audio_channels') and t['audio_channels'] + 'ch', 'YTS']
                name = ' '.join('[{}]'.format(p) if i else p for i, p in enumerate(x for x in parts if x))
                prettyPrinter({
                    'link': self._magnet(h, name),
                    'name': name,
                    'size': '{} B'.format(t.get('size_bytes') or -1),
                    'seeds': t.get('seeds', -1),
                    'leech': t.get('peers', -1),
                    'engine_url': self.url,
                    'desc_link': m.get('url') or self.url,
                    'pub_date': t.get('date_uploaded_unix') or -1,
                })
