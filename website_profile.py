"""
website_profile.py
──────────────────
"Profile a website" (/dashboard/profile/): a visitor enters the address of a
website and gets a company profile like the ones the dashboard opens from its
table, made on the spot from what the website says.

The site is read by the scraper in the new_tell_scraper repository, through
scrape_website.py. This module turns the result into the fields of a dashboard
row and hands it to the dashboard's own company_profile(), so both profiles
look the same and stay the same:

    keywords         the terms found that the dashboard also uses, in the same
                     neutral forms (keyword_forms.py)
    registered facts employees, founding year, activity... when the website
                     belongs to exactly one company in TELL
    classification   the registered one, or for a website TELL does not know:
                     category  } that of the NEIGHBOURS companies whose
                     tier      } keywords are most alike, if at least MIN_SHARE
                                 of them (weighted) agree; otherwise left open.
                     Checked on 1,000 registered companies with a website and 8
                     or more keywords, each judged by the others: 84% right on
                     category (given for 68% of them), 80% on tier (for 57%).
    stakeholder      value chain business, facilitator or governmental: from the
                     registered supply chain tier if there is one, otherwise by
                     the rules of stakeholder_class.py

At the top the profile shows only: textile related, stakeholder class, product
category and supply chain tier. The register's employees, founding year, legal
form and surface, and the company class (Frontrunner, ...) of the dashboard's
profile are left out here.

Below those facts the visitor is asked whether stakeholder class, product
category and tier are right, and can correct them (several values each). Each
answer is one line of JSON in FEEDBACK_PATH, with the website, what was shown and
what the visitor chose; no IP address. That file is all this page stores: no
database writes, and otherwise only a small cache in memory. Nothing in TELL
changes by an answer.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter, OrderedDict, defaultdict, deque
from urllib.parse import urlparse

import dash
from dash import Input, Output, State, dcc, html

import keyword_forms
import link_preview
import stakeholder_class

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TIME_LIMIT = 60             # seconds for the whole scrape, then it is stopped
QUEUE_LIMIT = 45            # seconds to wait for another visitor's scrape
PER_IP_PER_HOUR = 20
CACHE_SIZE = 100
CACHE_SECONDS = 24 * 3600
MAX_URL = 300
MAX_KEYWORDS = 60
NEIGHBOURS = 25
MIN_SHARE = 0.6
MIN_TERMS = 8               # fewer keywords than this say too little to compare
FEEDBACK_PATH = os.getenv('TELL_PROFILE_FEEDBACK') or os.path.join(
    BASE_DIR, 'data', 'profile_feedback.jsonl')     # data/ is not in git
FEEDBACK_PER_IP_PER_HOUR = 30

PROBLEMS = {
    'bad_url': 'That does not look like a website address. Try something like example.nl.',
    'dns_error': 'There is no website at this address. Check the spelling.',
    'timeout': 'The website took too long to answer.',
    'http_error': 'The website answered with an error, so there was nothing to read.',
    'robots_denied': 'This website asks automated readers to stay away (robots.txt), '
                     'so it was not read.',
    'ssl_error': 'No secure connection to this website could be made.',
    'redirect_loop': 'The website keeps redirecting and never shows a page.',
    'non_html': 'This address is a file, not a web page.',
    'unreachable': 'The website could not be reached.',
    'busy': 'Other websites are being read right now. Please try again in a minute.',
    'limited': 'You have profiled many websites this hour. Please try again later.',
    'failed': 'Something went wrong while reading this website. Please try again later.',
}

_one_at_a_time = threading.Semaphore(1)      # the server has 1 CPU and ~1 GB
_lock = threading.Lock()
_cache: OrderedDict[str, tuple[float, dict]] = OrderedDict()
_ip_hits: dict[str, deque] = {}
_ip_answers: dict[str, deque] = {}


# ── Reading the website ──────────────────────────────────────────────────────
def _allow(ip: str, seen=_ip_hits, limit=PER_IP_PER_HOUR) -> bool:
    """Count one scrape (or answer) against the visitor's hourly limit."""
    now = time.time()
    with _lock:
        # Forget visitors who have not asked for an hour
        for k in [k for k, v in seen.items() if v[-1] < now - 3600]:
            del seen[k]
        hits = seen.setdefault(ip, deque())
        while hits and hits[0] < now - 3600:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True


def scrape(url: str, scraper_dir: str, ip: str, logger) -> dict:
    """What the scraper found, or {'status': <key of PROBLEMS>}."""
    key = site_key(url)
    with _lock:
        hit = _cache.get(key)
    if hit and hit[0] > time.time() - CACHE_SECONDS:
        return hit[1]
    if not _allow(ip):
        return {'status': 'limited'}
    if not _one_at_a_time.acquire(timeout=QUEUE_LIMIT):
        return {'status': 'busy'}
    try:
        # Only what Python needs to start, not the database credentials
        env = {k: os.environ[k] for k in ('PATH', 'SYSTEMROOT', 'TEMP', 'TMP', 'LANG')
               if k in os.environ}
        run = subprocess.run(
            [sys.executable, os.path.join(BASE_DIR, 'scrape_website.py'), scraper_dir, url],
            capture_output=True, timeout=TIME_LIMIT, stdin=subprocess.DEVNULL,
            env={**env, 'PYTHONIOENCODING': 'utf-8', 'OPENBLAS_NUM_THREADS': '1'})
        if run.returncode:
            logger.warning('website profile: the scraper failed: %s',
                           run.stderr.decode('utf-8', 'replace')[-1500:])
            return {'status': 'failed'}
        found = json.loads(run.stdout.decode('utf-8'))
    except subprocess.TimeoutExpired:
        return {'status': 'timeout'}
    except (OSError, ValueError) as exc:
        logger.warning('website profile: %r', exc)
        return {'status': 'failed'}
    finally:
        _one_at_a_time.release()
    if found.get('status') == 'ok':
        with _lock:
            _cache[key] = (time.time(), found)
            while len(_cache) > CACHE_SIZE:
                _cache.popitem(last=False)
    return found


# ── Comparing with the companies in TELL ─────────────────────────────────────
def site_key(url) -> str:
    """'https://www.Example.nl/nl/' -> 'example.nl/nl': one spelling per site."""
    text = str(url or '').strip()
    if not re.match(r'https?://', text, re.I):
        text = 'https://' + text
    try:
        parsed = urlparse(text)
        host = (parsed.hostname or '').lower()
    except ValueError:
        return ''
    return re.sub(r'^www\.', '', host) + parsed.path.rstrip('/')


_ADDRESS_RE = re.compile(r"\b([1-9]\d{3})\s?([A-Z]{2})\b[\s,]+((?:[^\W\d_]|['’.\- ]){2,40})")


def _labels(column) -> set[str]:
    return {v for v in column.dropna().astype(str).str.strip() if v and v != 'No match'}


class Reference:
    """The dashboard's companies, as a scraped website is compared with them."""

    def __init__(self, data, forms):
        self.data, self.forms = data, forms
        self.by_site = defaultdict(list)
        for idx, website in data['website'].items():
            if isinstance(website, str) and website.strip():
                self.by_site[site_key(website)].append(idx)
        self.places = {c.lower(): (c, r) for c, r in zip(data['city'], data['region'])
                       if isinstance(c, str)}
        counts = Counter(t for tags in data['tag_list'] for t in tags)
        # Squared idf: the rarer a keyword, the more sharing it says
        self.weight = {t: math.log(len(data) / n) ** 2 for t, n in counts.items()}
        self.companies = [
            (idx, tags, math.sqrt(sum(self.weight[t] for t in tags)))
            for idx, tags in data['tag_list'].items() if len(tags) >= MIN_TERMS]
        # What a visitor can choose when correcting the classification
        self.choices = {
            'stakeholder': [stakeholder_class.BUSINESS, stakeholder_class.FACILITATOR,
                            stakeholder_class.GOVERNMENTAL],
            'category': sorted(_labels(data['Predicted_Category'])),
            'tier': sorted(_labels(data['Predicted_Tier'])),
        }

    def registered(self, *urls) -> list:
        """Companies registered with one of these websites. A company whose
        registered address has a path (facebook.com/name) only matches that."""
        for url in urls:
            key = site_key(url)
            for k in (key, key.split('/')[0]):
                if k and k in self.by_site:
                    return self.by_site[k]
        return []

    def keywords(self, terms) -> list[str]:
        """The terms the dashboard knows, in its own forms. The rest is mostly
        names, streets and navigation, which the dashboard's list drops too."""
        return [t for t in keyword_forms.apply(terms, self.forms)
                if t in self.weight][:MAX_KEYWORDS]

    def estimate(self, keywords) -> dict:
        """{column: label} for category and tier, from the most similar companies."""
        if len(keywords) < MIN_TERMS:
            return {}
        mine = set(keywords)
        scored = []
        for idx, tags, norm in self.companies:
            shared = sum(self.weight[t] for t in tags if t in mine)
            if shared:
                scored.append((shared / norm, idx))
        nearest = sorted(scored, reverse=True)[:NEIGHBOURS]
        out = {}
        for column in ('Predicted_Category', 'Predicted_Tier'):
            votes = Counter()
            for score, idx in nearest:
                votes[self.data.at[idx, column]] += score
            if votes:
                label, won = votes.most_common(1)[0]
                if won / sum(votes.values()) >= MIN_SHARE and label != 'No match':
                    out[column] = label
        return out

    def place(self, text) -> dict:
        """Postcode, city and region of the first Dutch address in the text."""
        for m in _ADDRESS_RE.finditer(text or ''):
            words = m[3].split()
            for n in range(min(4, len(words)), 0, -1):
                known = self.places.get(' '.join(words[:n]).lower())
                if known:
                    return {'postcode': f'{m[1]} {m[2]}', 'city': known[0], 'region': known[1]}
        return {}


# ── The profile ──────────────────────────────────────────────────────────────
TEXTILE_LABELS = {'yes': 'Yes', 'adjacent': 'Partly', 'no': 'No', 'unknown': 'Unclear'}


def _note(*children):
    return html.Div(list(children), className='tell-wp-note')


def _readable(evidence: str) -> str:
    """The scraper's evidence in plain words: 'domain:mode; textiel-compound x2'
    -> 'mode (in the domain name), compounds with textiel ×2'."""
    evidence = re.sub(r'domain:([^;]+)', r'\1 (in the domain name)', evidence)
    evidence = re.sub(r'([^;,( ]+)-compound', r'compounds with \1', evidence)
    return re.sub(r' x(\d+)', r' ×\1', evidence).replace(';', ',')


def _present(value):
    """None for an empty or missing value (NaN from the table included)."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    text = str(value).strip()
    return text or None


def _stakeholder(found, tier=None) -> str | None:
    """The stakeholder class. A company TELL has placed in the supply chain is a
    value chain business whatever its website reads like; 'No tier' is what the
    organisations outside the chain have, so those are judged by their website."""
    if tier and tier not in ('No tier', 'No match'):
        return stakeholder_class.BUSINESS
    host = site_key(found['final_url']).split('/')[0]
    return stakeholder_class.classify(found['website_words'], found['name'],
                                      found['description'], host, found['textile'])


# ── Is the classification right? ─────────────────────────────────────────────
FEEDBACK_FIELDS = (('stakeholder', 'Stakeholder class'), ('category', 'Product category'),
                   ('tier', 'Supply chain tier'))


def _feedback(ref, context):
    """The question under the facts, and the dropdowns to correct them with.
    `context` (website, what was shown) goes back with the answer."""
    shown = context['shown']
    return html.Div([
        dcc.Store(id='wp-fb-context', data=context),
        html.Div([
            html.Span('Are the stakeholder class, product category and tier right?',
                      className='tell-wp-fb-question'),
            html.Div([
                html.Button('Yes', id='wp-fb-yes', n_clicks=0, className='tell-wp-fb-button'),
                html.Button('No, correct them', id='wp-fb-no', n_clicks=0,
                            className='tell-wp-fb-button tell-wp-fb-button-alt'),
            ], className='tell-wp-fb-buttons'),
        ], id='wp-fb-ask', className='tell-wp-fb-ask'),
        html.Div([
            html.P('Choose what applies. Several values per field are possible.',
                   className='tell-profile-muted'),
            *[html.Div([
                html.Label(label, htmlFor=f'wp-fb-{field}', className='tell-profile-stat-label'),
                dcc.Dropdown(id=f'wp-fb-{field}', options=ref.choices[field],
                             value=[shown[field]] if shown[field] in ref.choices[field] else [],
                             multi=True, placeholder='Choose one or more'),
            ], className='tell-wp-fb-field') for field, label in FEEDBACK_FIELDS],
            html.Button('Save correction', id='wp-fb-save', n_clicks=0,
                        className='tell-wp-fb-button'),
        ], id='wp-fb-edit', className='tell-wp-fb-edit', style={'display': 'none'}),
        html.Div(id='wp-fb-done', role='status', className='tell-wp-fb-done'),
    ], className='tell-wp-fb')


def save_feedback(ref, context, answer, chosen, ip) -> tuple[bool, str]:
    """Store one answer: (saved, the message for the visitor)."""
    if not _allow(ip, _ip_answers, FEEDBACK_PER_IP_PER_HOUR):
        return False, 'You have sent many answers this hour. Please try again later.'
    # The context comes back from the browser, so take only what is expected
    context = context if isinstance(context, dict) else {}
    shown = context.get('shown') if isinstance(context.get('shown'), dict) else {}
    record = {
        'time': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'site': str(context.get('site') or '')[:MAX_URL],
        'url': str(context.get('url') or '')[:MAX_URL],
        'name': str(context.get('name') or '')[:200],
        'org_id': context.get('org_id') if isinstance(context.get('org_id'), int) else None,
        'source': context.get('source') if context.get('source') in ('registered', 'estimate') else None,
        'textile': context.get('textile') if context.get('textile') in TEXTILE_LABELS else None,
        'shown': {f: shown.get(f) if shown.get(f) in ref.choices[f] else None
                  for f, _ in FEEDBACK_FIELDS},
        'answer': answer,
    }
    if answer == 'corrected':
        record['chosen'] = {f: [v for v in (chosen.get(f) or []) if v in ref.choices[f]]
                            for f, _ in FEEDBACK_FIELDS}
    try:
        os.makedirs(os.path.dirname(FEEDBACK_PATH), exist_ok=True)
        with _lock, open(FEEDBACK_PATH, 'a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
    except OSError:
        return False, 'Your answer could not be saved. Please try again later.'
    return True, 'Thank you, your answer was saved.'


def build_profile(found, ref, company_profile, load_details, stat, section):
    """The profile of a scraped website, as a list of Dash components."""
    keywords = ref.keywords(found['terms'])
    matches = ref.registered(found['input_url'], found['final_url'])
    languages = ', '.join(found['languages'])
    live = {'emails': '; '.join(found['emails']), 'languages': languages}
    textile = found['textile']

    if len(matches) == 1:
        row = ref.data.loc[matches[0]].to_dict()
        row.update(tag_list=keywords, company_class=None)
        stakeholder = _stakeholder(found, row.get('Predicted_Tier'))
        details = {**load_details(int(row['id'])), **live} if row.get('id') else live
        note = _note(html.Strong('This company is in TELL. '),
                     'Its activity and classification come from the TELL database; the '
                     'contacts and keywords were read from the website.')
    else:
        place = ref.place(found['website_words'])
        row = {'trade_name': found['name'], 'website': found['final_url'],
               'city': place.get('city'), 'region': place.get('region'), 'tag_list': keywords}
        details = {**live, 'postcode': place.get('postcode')}
        stakeholder = _stakeholder(found)
        # Product category and tier are about companies in the chain
        estimate = (ref.estimate(keywords) if textile in ('yes', 'adjacent')
                    and stakeholder in (stakeholder_class.BUSINESS, None) else {})
        row.update(estimate)
        if matches:
            note = [html.Strong(f'{len(matches)} companies in TELL use this website. '),
                    'This profile describes the website, not one of them.']
        else:
            note = [html.Strong('This website is not in TELL. '),
                    'Everything below was read from the website.']
        note = _note(*note, ' The classification is an estimate from its keywords.'
                     if estimate else '')

    # The classification goes in the row of facts at the top, so the
    # dashboard's profile is asked without it (no 'Classification' section)
    category = _present(row.pop('Predicted_Category', None))
    tier = _present(row.pop('Predicted_Tier', None))
    head, _register_stats, *sections = company_profile(row, details)
    stats = html.Div([
        stat('Textile related', TEXTILE_LABELS[textile]),
        stat('Stakeholder class', stakeholder),
        stat('Product category', category),
        stat('Supply chain tier', tier),
    ], className='tell-profile-stats')
    org_id = row.get('id') if len(matches) == 1 else None
    feedback = _feedback(ref, {
        'site': site_key(found['final_url']), 'url': found['final_url'], 'name': found['name'],
        'org_id': int(org_id) if _present(org_id) is not None else None,
        'source': 'registered' if len(matches) == 1 else 'estimate', 'textile': textile,
        'shown': {'stakeholder': stakeholder, 'category': category, 'tier': tier}})

    about = ([section('In their own words', html.P(found['description']))]
             if found['description'] else [])
    evidence = found['adjacent_evidence' if textile == 'adjacent' else 'textile_evidence']
    relevance = section(
        'Textile relevance',
        html.P([html.Strong(TEXTILE_LABELS[textile]),
                html.Span(f" · {_readable(found['textile_reason'])}",
                          className='tell-profile-muted')]),
        html.P('Words found: ' + _readable(evidence),
               className='tell-profile-muted') if evidence else None)
    if not keywords:
        sections.append(section('Keywords', html.P(
            'None. This website has hardly any text that can be read without a browser.'
            if len(found['website_words'].split()) < 60 else
            'None of the words on this website are keywords in TELL.',
            className='tell-profile-muted')))
    return [note, html.Div([head, stats, feedback, *about, *sections, relevance],
                           className='tell-profile tell-wp-profile')]


# ── The page ─────────────────────────────────────────────────────────────────
def register(server, base, scraper_dir, data, forms, company_profile, load_details, stat, section):
    """Add the page to the dashboard's Flask server, at `base` + 'profile/'.

    A small Dash app of its own on the same server, so it shares the assets
    and the loaded companies but none of the dashboard's callbacks. The last
    four arguments are the dashboard's own profile helpers.
    """
    ref = Reference(data, forms)
    app = dash.Dash(
        __name__, server=server, url_base_pathname=base + 'profile/',
        title='Profile a website – TELL', update_title=None,
        # The answer's buttons and dropdowns come with each profile
        suppress_callback_exceptions=True,
        external_stylesheets=['https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap'],
        meta_tags=link_preview.meta_tags(
            'Profile a website – TELL',
            "Enter a company's website to see how the TELL classifies it: "
            'its place in the textile supply chain and its keywords.'))

    app.layout = html.Div([
        html.Header([
            html.A(html.Img(src='https://newtexeco.nl/wp-content/uploads/2023/12/logo_2x.png',
                            alt='NewTexEco'),
                   href='../../', className='tell-brand', title='Back to the TELL home page'),
            html.Div('Profile a website', className='tell-page-title'),
            html.A([html.Span('←', **{'aria-hidden': 'true'}), ' Back to companies'],
                   href='../', className='tell-home'),
        ], className='tell-header'),
        html.Main([
            html.P('Enter the website of a company to get its profile: its keywords, its '
                   'contacts and its place in the textile sector.', className='tell-wp-lead'),
            html.Div([
                dcc.Input(id='wp-url', type='text', placeholder='Website, e.g. example.nl',
                          maxLength=MAX_URL, autoFocus=True, inputMode='url',
                          className='tell-wp-input'),
                html.Button('Create profile', id='wp-go', n_clicks=0, className='tell-wp-button'),
            ], className='tell-wp-form'),
            html.Div(id='wp-status', className='tell-wp-status', role='status'),
            html.Div(id='wp-result'),
        ], className='tell-wp'),
    ])

    @app.callback(
        Output('wp-result', 'children'),
        Input('wp-go', 'n_clicks'),
        Input('wp-url', 'n_submit'),
        State('wp-url', 'value'),
        prevent_initial_call=True,
        running=[(Output('wp-go', 'disabled'), True, False),
                 (Output('wp-status', 'children'),
                  'Reading the website. This can take up to half a minute.', ''),
                 (Output('wp-result', 'style'), {'display': 'none'}, {})],
    )
    def create_profile(_clicks, _submit, url):
        from flask import request
        url = str(url or '').strip()[:MAX_URL]
        if '.' not in site_key(url):
            return _note(PROBLEMS['bad_url'])
        # X-Real-IP is set by Nginx; X-Forwarded-For can be made up by the visitor
        ip = request.headers.get('X-Real-IP') or request.remote_addr or '-'
        found = scrape(url, scraper_dir, ip, server.logger)
        if found.get('status') != 'ok':
            return _note(PROBLEMS.get(found.get('status'), PROBLEMS['failed']))
        return build_profile(found, ref, company_profile, load_details, stat, section)

    @app.callback(
        Output('wp-fb-edit', 'style', allow_duplicate=True),
        Input('wp-fb-no', 'n_clicks'),
        prevent_initial_call=True,
    )
    def open_correction(_clicks):
        return {}

    @app.callback(
        Output('wp-fb-done', 'children'),
        Output('wp-fb-ask', 'style'),
        Output('wp-fb-edit', 'style'),
        Input('wp-fb-yes', 'n_clicks'),
        Input('wp-fb-save', 'n_clicks'),
        State('wp-fb-context', 'data'),
        *[State(f'wp-fb-{field}', 'value') for field, _ in FEEDBACK_FIELDS],
        prevent_initial_call=True,
    )
    def answer(_yes, _save, context, *values):
        from flask import request
        if not dash.ctx.triggered_id or not (_yes or _save):
            raise dash.exceptions.PreventUpdate
        ip = request.headers.get('X-Real-IP') or request.remote_addr or '-'
        kind = 'confirmed' if dash.ctx.triggered_id == 'wp-fb-yes' else 'corrected'
        chosen = {f: v if isinstance(v, list) else [] for (f, _), v in zip(FEEDBACK_FIELDS, values)}
        saved, message = save_feedback(ref, context, kind, chosen, ip)
        if not saved:               # keep the buttons, to try again
            return message, dash.no_update, dash.no_update
        hidden = {'display': 'none'}
        return message, hidden, hidden

    return app
