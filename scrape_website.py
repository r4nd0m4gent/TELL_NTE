"""
scrape_website.py
─────────────────
Read one company website with the scraper in the new_tell_scraper repository
and print what it found as JSON. Run by website_profile.py, as a process of its
own:

    python scrape_website.py <scraper folder> <url>

A separate process because the address comes from a visitor of a public page:
a site that is slow, huge or built to choke a parser can then be stopped at a
time limit without taking the dashboard along, and the process is started
without the dashboard's environment (the database password is in there).

The scraper itself is used as it is: web_scraper.scrape_site() reads the site,
translate_keywords turns its Dutch keywords into the English ones the dashboard
uses (dictionary and cache only, nothing is sent to a translator). What this
file adds is the guard on where it may connect to (public_adapter), and the
site's name and description, which scrape_site does not return.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sys
import time
from dataclasses import asdict
from urllib.parse import urlparse

SITE_BUDGET = 25.0          # seconds for all requests to one site together
REQUEST_TIMEOUT = 8.0
MAX_PAGES = 4               # home page + contact / about / product pages
MAX_BYTES = 1_500_000       # per page
PORTS = (80, 443)


def is_public(address: str) -> bool:
    """Whether an IP address is on the public internet."""
    ip = ipaddress.ip_address(address.split('%')[0])
    ip = getattr(ip, 'ipv4_mapped', None) or ip
    return ip.is_global and not ip.is_multicast


def public_adapter(deadline: float):
    """A requests adapter that only connects to public addresses on the web
    ports, so a visitor cannot use the page to reach the server itself or its
    private network (localhost, 10.x, the cloud metadata address). The check is
    on the connection, so it also covers redirects, robots.txt and sub-pages.
    """
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
    from urllib3.exceptions import NewConnectionError

    class Guard:
        def _new_conn(self):
            if self.port not in PORTS:
                raise NewConnectionError(self, f'port {self.port} is not allowed')
            try:
                found = socket.getaddrinfo(self._dns_host, self.port, type=socket.SOCK_STREAM)
            except (OSError, UnicodeError):
                found = []           # let the normal connect report the DNS error
            if not all(is_public(f[4][0]) for f in found):
                raise NewConnectionError(self, 'not a public address')
            sock = super()._new_conn()
            # The name is resolved again for the connection, and may by then
            # point elsewhere: check where it actually went.
            if not is_public(sock.getpeername()[0]):
                sock.close()
                raise NewConnectionError(self, 'not a public address')
            return sock

    class PublicHTTP(Guard, HTTPConnection):
        pass

    class PublicHTTPS(Guard, HTTPSConnection):
        pass

    class HTTPPool(HTTPConnectionPool):
        ConnectionCls = PublicHTTP

    class HTTPSPool(HTTPSConnectionPool):
        ConnectionCls = PublicHTTPS

    class PublicAdapter(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {'http': HTTPPool, 'https': HTTPSPool}

        def send(self, request, **kwargs):
            response = super().send(request, **kwargs)
            # The scraper caps the pages it reads, but not robots.txt or the
            # body of a redirect. Cap every body here.
            stream = response.raw.stream

            def capped(*args, **kw):
                size = 0
                for chunk in stream(*args, **kw):
                    yield chunk
                    size += len(chunk)
                    if size > MAX_BYTES or time.monotonic() > deadline:
                        return
            response.raw.stream = capped
            return response

    return PublicAdapter()


def _squash(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', text.lower())


def site_identity(soup, url: str) -> tuple[str, str]:
    """(name, description) as the site gives them itself. The name is the part
    of its title that matches its own domain ('Home | Van Dijk Textiel' on
    vandijktextiel.nl), else what it calls itself, else the domain."""
    def meta(*names):
        for name in names:
            tag = (soup.find('meta', attrs={'property': name})
                   or soup.find('meta', attrs={'name': name}))
            if tag and (tag.get('content') or '').strip():
                return ' '.join(tag['content'].split())
        return ''

    host = re.sub(r'^www\.', '', urlparse(url).hostname or '')
    label = _squash(host.rsplit('.', 1)[0])
    site_name = meta('og:site_name')
    title = ' '.join(soup.title.get_text().split()) if soup.title else ''
    parts = [p.strip() for p in re.split(r'\s+[-–—|·•»]\s+|\s*\|\s*|:\s+', title) if p.strip()]
    name = next((c for c in [site_name, *parts] if len(c) <= 60 and len(_squash(c)) > 2
                 and (_squash(c) in label or label in _squash(c))), None)
    return (name or site_name[:60] or host), meta('description', 'og:description')[:500]


def english_terms(result, url: str) -> list[str]:
    """The site's keywords in English, in the order the dashboard lists them:
    the scraper's TELL tags, its keywords, then its two-word terms."""
    import translate_keywords as tk

    def cleaned(pairs):
        return [t for t in (tk.clean_term(term) for term, _ in pairs) if t]

    terms = tk.build_vocabulary([cleaned(result.keywords), cleaned(result.bigrams),
                                 cleaned(result.new_bigrams)])
    cache = tk.Cache(tk.CACHE_PATH)
    try:
        mapping = tk.resolve(terms, cache, offline=True, verbose=False)
    finally:
        cache.close()
    english = tk.english_sequence(terms, mapping, tk.host_key(url))
    return list(dict.fromkeys([*result.tags, *filter(None, english.split(', '))]))


def main() -> int:
    scraper_dir, raw_url = sys.argv[1], sys.argv[2]
    try:
        # If memory runs out, this process should go, not the dashboard (Linux)
        with open('/proc/self/oom_score_adj', 'w') as f:
            f.write('1000')
    except OSError:
        pass
    # vendor/: the scraper's own dependencies, where the Python running this
    # does not have them (the dev server shares production's virtualenv)
    sys.path += [scraper_dir, os.path.join(scraper_dir, 'vendor')]
    import web_scraper

    web_scraper.MAX_BYTES = MAX_BYTES
    url = web_scraper.normalise_url(raw_url)
    if not url:
        print(json.dumps({'status': 'bad_url'}))
        return 0

    responses = []
    session = web_scraper.build_session()
    session.trust_env = False
    adapter = public_adapter(time.monotonic() + SITE_BUDGET)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    session.hooks['response'].append(lambda r, *a, **k: responses.append(r))
    robots = web_scraper.RobotsCache(session, web_scraper.DEFAULT_HEADERS['User-Agent'],
                                     timeout=5.0)

    result = web_scraper.scrape_site(url, session, robots, timeout=REQUEST_TIMEOUT,
                                     max_pages=MAX_PAGES, delay=0.2, textile_threshold=8.0,
                                     site_budget=SITE_BUDGET)
    out = asdict(result)
    if result.status == 'ok':
        home = next((r for r in responses
                     if r.url == result.final_url and r.status_code == result.http_status), None)
        out['name'], out['description'] = site_identity(
            web_scraper.make_soup(home.text if home is not None else ''), result.final_url)
        out['terms'] = english_terms(result, result.final_url)
    print(json.dumps(out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
