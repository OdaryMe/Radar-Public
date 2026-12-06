"""Read-only employer APIs and public vacancy RSS."""
import hashlib
import re
from email.utils import parsedate_to_datetime
from time import time
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from radar_family import Job, clean

XSOLLA = 'https://api.lever.co/v0/postings/xsolla?location=Serbia&mode=json&limit=50'
SUPABASE = 'https://api.ashbyhq.com/posting-api/job-board/supabase'
HABR = 'https://career.habr.com/vacancies/rss?q=Product%20Manager'
CANONICAL = 'https://boards-api.greenhouse.io/v1/boards/canonical/jobs'


def entry(source, company, title, geo, mode, link, host, contract='', excerpt=''):
    title, company = clean(title), clean(company)
    if not title or not company or not isinstance(link, str) or len(link) > 500 or any(ord(c) <= 32 for c in link):
        return None
    u = urlsplit(link)
    if u.scheme != 'https' or u.netloc != host or not u.path:
        return None
    key = hashlib.sha256((u.netloc + u.path).encode()).hexdigest()[:32]
    return Job(f'career:{key}', source, title, company, clean(geo, 240), mode, link,
               excerpt=clean(excerpt, 180)), (), (), clean(contract, 40)


def items(rows):
    if not isinstance(rows, list):
        raise ValueError('invalid feed')
    return (r for r in rows[:1000] if isinstance(r, dict))


def mode(value):
    return {'remote': 'remote', 'hybrid': 'hybrid', 'on-site': 'onsite', 'onsite': 'onsite'}.get(clean(value).lower(), 'unknown')


def lever(body):
    out = []
    for r in items(body):
        c = r.get('categories') or {}
        if not isinstance(c, dict):
            c = {}
        locations = c.get('allLocations')
        geo = '; '.join(x for x in locations if isinstance(x,str)) if isinstance(locations, list) else c.get('location')
        row = entry('Xsolla · Lever', 'Xsolla', r.get('text'), geo, mode(r.get('workplaceType')),
                    r.get('hostedUrl'), 'jobs.lever.co', c.get('commitment'), r.get('descriptionPlain'))
        if row:
            out.append(row)
    return out


def ashby(body):
    out = []
    for r in items(body.get('jobs')):
        if r.get('isListed') is not True:
            continue
        row = entry('Supabase · Ashby', 'Supabase', r.get('title'), r.get('location'), mode(r.get('workplaceType')),
                    r.get('jobUrl'), 'jobs.ashbyhq.com', r.get('employmentType'), r.get('descriptionPlain'))
        if row:
            out.append(row)
    return out


def canonical(body):
    out = []
    for r in items(body.get('jobs')):
        geo = (r.get('location') or {}).get('name') or ''
        row = entry('Canonical · Greenhouse', 'Canonical', r.get('title'), geo,
                    'remote' if geo.lower().startswith('home based') else 'unknown',
                    r.get('absolute_url'), 'job-boards.greenhouse.io')
        if row:
            out.append(row)
    return out


def habr(raw, now=None):
    if '<!doctype' in raw.casefold() or '<!entity' in raw.casefold():
        raise ValueError('unexpected RSS declaration')
    root = ET.fromstring(raw)
    out = []
    now = time() if now is None else now
    for e in root.findall('./channel/item')[:100]:
        title = e.findtext('title') or ''
        desc = e.findtext('description') or ''
        try:
            stamp = parsedate_to_datetime(e.findtext('pubDate') or '').timestamp()
        except (ValueError, TypeError, OverflowError):
            continue
        if not -86400 <= now - stamp <= 30 * 86400:
            continue
        company = e.findtext('author') or e.findtext('{http://purl.org/dc/elements/1.1/}creator')
        if not company:
            found = re.search(r'Компания\s+«([^»]+)»', desc)
            company = found[1] if found else 'Компания не указана'
        row = entry('Хабр Карьера · RSS', company, title, '',
                    'remote' if 'можно удалённо' in desc.casefold() else 'unknown',
                    e.findtext('link'), 'career.habr.com')
        if row:
            out.append(row)
    return out


NORDEUS = 'https://boards-api.greenhouse.io/v1/boards/nordeus/jobs'


def nordeus(body):
    out = []
    for r in items(body.get('jobs')):
        jid = r.get('id')
        if type(jid) is not int or jid <= 0:
            continue
        suffix = f'www.nordeus.com/careers?gh_jid={jid}'
        if r.get('absolute_url') not in ('http://' + suffix, 'https://' + suffix):
            continue
        geo = (r.get('location') or {}).get('name') or ''
        row = entry('Nordeus / Greenhouse', 'Nordeus', r.get('title'), geo, 'unknown', 'https://' + suffix, 'www.nordeus.com')
        if row:
            from dataclasses import replace
            out.append((replace(row[0], key=f'greenhouse:{jid}'), *row[1:]))
    return out
