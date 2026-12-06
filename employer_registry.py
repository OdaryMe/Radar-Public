"""Allowlisted employer boards: add a row, not a bespoke parser."""
from functools import partial
from urllib.parse import urlsplit
from dataclasses import replace

from radar_family import clean
from additional_feeds import entry, items, mode

# kind, employer, board slug, documented Lever query, mirror host, location focus
BOARDS = (
    ('greenhouse', 'JetBrains', 'jetbrains', '', '', ''),
    ('greenhouse', 'Canonical', 'canonical', '', '', ''),
    ('greenhouse', 'Nordeus', 'nordeus', '', 'www.nordeus.com', ''),
    ('lever', 'Xsolla', 'xsolla', '&location=Serbia&limit=50', '', ''),
    ('ashby', 'Supabase', 'supabase', '', '', ''),
    ('greenhouse', 'Databricks', 'databricks', '', 'databricks.com', 'serbia|belgrade|worldwide|global'),
    ('ashby', 'n8n', 'n8n', '', '', ''),
    ('ashby', 'DeepL', 'deepl', '', '', ''),
    ('ashby', 'Parloa', 'parloa', '', '', ''),
    ('greenhouse', 'Bitpanda', 'bitpanda', '', '', ''),
    ('greenhouse', 'Contentful', 'contentful', '', '', ''),
)


def board_rows(body, kind, employer, slug, mirror, focus):
    if kind != 'lever' and not isinstance(body, dict):
        raise ValueError('invalid ATS response')
    result = []
    names = {'greenhouse': 'Greenhouse', 'lever': 'Lever', 'ashby': 'Ashby'}
    for r in items(body if kind == 'lever' else body.get('jobs')):
        contract = ''
        if kind == 'lever':
            c = r.get('categories')
            c = c if isinstance(c, dict) else {}
            locs = c.get('allLocations')
            geo = '; '.join(x for x in locs if isinstance(x, str)) if isinstance(locs, list) and locs else c.get('location')
            title, link, fmt, contract = r.get('text'), r.get('hostedUrl'), mode(r.get('workplaceType')), c.get('commitment')
        elif kind == 'ashby':
            if r.get('isListed') is not True:
                continue
            title, link, geo, fmt, contract = (r.get('title'), r.get('jobUrl'), r.get('location'),
                                                  mode(r.get('workplaceType')), r.get('employmentType'))
            labels = []
            secondary = r.get('secondaryLocations')
            for loc in [r, *(secondary if isinstance(secondary, list) else [])]:
                if not isinstance(loc, dict):
                    continue
                address = loc.get('address')
                postal = address.get('postalAddress') if isinstance(address, dict) else None
                for value in (loc.get('location'), postal.get('addressCountry') if isinstance(postal, dict) else None):
                    label = clean(value)
                    if label and label not in labels:
                        labels.append(label)
            geo = '; '.join(labels)
        else:
            location = r.get('location')
            geo = clean(location.get('name'), 500) if isinstance(location, dict) else ''
            if focus and not any(word in geo.casefold() for word in focus.split('|')):
                continue
            link = r.get('absolute_url')
            if mirror == 'www.nordeus.com' and isinstance(link, str) and link.startswith('http://www.nordeus.com/'):
                link = 'https://' + link[7:]
            title, fmt = r.get('title'), 'remote' if ';' not in geo and geo.casefold().startswith(('remote', 'home based')) else 'unknown'
        try:
            url = urlsplit(link) if isinstance(link, str) else None
        except ValueError:
            continue
        if not url:
            continue
        if kind == 'greenhouse':
            direct = url.netloc in {'job-boards.eu.greenhouse.io', 'job-boards.greenhouse.io', 'boards.greenhouse.io'} and url.path.startswith(f'/{slug}/jobs/')
            mirrored = bool(mirror and mirror == url.netloc and f'gh_jid={r.get("id")}' in url.query.split('&'))
            if not (direct or mirrored) or type(r.get('id')) is not int:
                continue
        else:
            host = 'jobs.lever.co' if kind == 'lever' else 'jobs.ashbyhq.com'
            if url.netloc != host or not url.path.casefold().startswith(f'/{slug.casefold()}/'):
                continue
        row = entry(f'{employer} · {names[kind]}', employer, title, geo, fmt, link, url.netloc, contract)
        if row:
            if kind == 'greenhouse':
                row = (replace(row[0], key=f'greenhouse:{r["id"]}'), *row[1:])
            if kind == 'ashby':
                row = (replace(row[0], geography=geo), *row[1:])
            result.append(row)
    return result


def board_sources(boards=BOARDS):
    for kind, employer, slug, params, mirror, focus in boards:
        url = {'greenhouse': f'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs',
               'lever': f'https://api.lever.co/v0/postings/{slug}?mode=json{params}',
               'ashby': f'https://api.ashbyhq.com/posting-api/job-board/{slug}'}[kind]
        yield url, partial(board_rows, kind=kind, employer=employer, slug=slug, mirror=mirror, focus=focus)
