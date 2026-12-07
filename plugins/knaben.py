#VERSION: 1.11
#AUTHORS: Iris
#
# qBittorrent search plugin for Knaben (https://knaben.org)
# Knaben is a meta-search engine that caches results from many public trackers.
# Uses the Knaben JSON API: POST https://api.knaben.org/v1

import json
import urllib.request
from datetime import datetime
from urllib.parse import unquote, quote

import helpers  # noqa: F401  (imported so qBittorrent's proxy settings apply)
from novaprinter import prettyPrinter


class knaben(object):
    url = 'https://knaben.org'
    name = 'Knaben'
    api_url = 'https://api.knaben.org/v1'

    # qBittorrent category -> Knaben category IDs
    supported_categories = {
        'all': None,
        'movies': [3000000],
        'tv': [2000000],
        'music': [1000000],
        'games': [4001000],
        'software': [4002000],
        'anime': [6000000],
    }

    # Tune these if you like
    max_results = 150   # results per search
    hide_unsafe = True  # let Knaben filter results it flags as unsafe
    hide_xxx = False    # adult results stay in: Scanarr lists and files them as Extras

    def _post(self, payload):
        data = json.dumps(payload).encode('utf-8')
        req = urllib.request.Request(
            self.api_url,
            data=data,
            headers={
                'Content-Type': 'application/json',
                'Accept': 'application/json',
                'User-Agent': 'Mozilla/5.0 (qBittorrent Knaben plugin)',
            },
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode('utf-8'))

    @staticmethod
    def _to_timestamp(date_str):
        if not date_str:
            return -1
        try:
            return int(datetime.fromisoformat(str(date_str).replace('Z', '+00:00')).timestamp())
        except (ValueError, TypeError):
            return -1

    def search(self, what, cat='all'):
        query = unquote(what).strip()
        if not query:
            return

        payload = {
            'search_type': '100%',
            'search_field': 'title',
            'query': query,
            'order_by': 'seeders',
            'order_direction': 'desc',
            'size': self.max_results,
            'hide_unsafe': self.hide_unsafe,
            'hide_xxx': self.hide_xxx,
        }
        categories = self.supported_categories.get(cat)
        if categories:
            payload['categories'] = categories

        try:
            result = self._post(payload)
        except Exception:
            return  # network/API error: return no results instead of breaking the search tab

        for hit in result.get('hits', []):
            magnet = hit.get('magnetUrl')
            if not magnet and hit.get('hash'):
                magnet = 'magnet:?xt=urn:btih:{}&dn={}'.format(hit['hash'], quote(hit.get('title', '')))
            link = magnet or hit.get('link')
            if not link:
                continue

            prettyPrinter({
                'link': link,
                'name': hit.get('title', 'Unknown'),
                'size': '{} B'.format(hit.get('bytes') or -1),
                'seeds': hit.get('seeders', -1),
                'leech': hit.get('peers', -1),
                'engine_url': self.url,
                # '#extras' marks Knaben's XXX category (5xxxxxx; qBittorrent passes no category): Scanarr files it in Extras
                'desc_link': (hit.get('details') or '{}/search/{}'.format(self.url, quote(query))).split('#')[0] +
                             ('#extras' if any(str(c).startswith('5') and len(str(c)) == 7 for c in hit.get('categoryId') or []) else ''),
                'pub_date': self._to_timestamp(hit.get('date')),
            })
