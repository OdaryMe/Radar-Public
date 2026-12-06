"""Personal Radar preview. Standard library only; no Telegram or shared state."""
import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ENDPOINT = 'https://jobicy.com/api/jobs?count=100&tag=product%20manager,product%20owner,product%20lead,head%20of%20product'
ID = re.compile(r'[a-z][a-z0-9_-]*:[a-zA-Z0-9_-]{1,64}\Z')
DEFAULT = dict(country='', format='any', currency='', annual_min=None,
               roles=[], keywords=[])


@dataclass(frozen=True)
class Job:
    key: str
    source: str
    title: str
    company: str
    geography: str
    format: str
    url: str
    currency: str = ''
    annual_max: int | None = None
    excerpt: str = ''


class Source(Protocol):
    def fetch(self) -> list[Job]: ...


def clean(value, size=180):
    return ' '.join(value.split())[:size] if isinstance(value, str) else ''


def positive(value):
    return value if type(value) is int and value > 0 else None


class Jobicy:
    def fetch(self):
        request = Request(ENDPOINT, headers={'Accept': 'application/json', 'User-Agent': 'FamilyRadar/0.1'})
        with urlopen(request, timeout=20) as response:
            body = response.read(12_000_001)
        if len(body) > 12_000_000:
            raise ValueError('Jobicy: response too large')
        return self.parse(json.loads(body))

    @staticmethod
    def parse(body):
        if not isinstance(body, dict) or body.get('success') is False or not isinstance(body.get('jobs'), list):
            raise ValueError('Jobicy: invalid response')
        jobs = []
        for row in body['jobs']:
            if not isinstance(row, dict) or not positive(row.get('id')):
                continue
            title = clean(row.get('jobTitle'))
            link = clean(row.get('url'), 500)
            try:
                url = urlsplit(link)
            except ValueError:
                continue
            if not (title and url.scheme == 'https' and url.netloc == 'jobicy.com' and url.path.startswith('/jobs/')):
                continue
            jobs.append(Job(f"jobicy:{row['id']}", 'Jobicy', title, clean(row.get('companyName')),
                            clean(row.get('jobGeo')), 'remote', link, clean(row.get('salaryCurrency')).upper(),
                            positive(row.get('annualSalaryMax')),
                            clean(row.get('jobExcerpt'), 1000)))
        return jobs


SOURCES: tuple[Source, ...] = (Jobicy(),)


def profile(data):
    if not isinstance(data, dict) or set(data) - DEFAULT.keys():
        raise ValueError('Invalid profile fields')
    p = DEFAULT | data
    if not isinstance(p['country'], str) or not isinstance(p['currency'], str):
        raise ValueError('Country and currency must be strings')
    p['country'] = clean(p['country'])
    p['currency'] = p['currency'].strip().upper()
    if p['format'] not in ('any', 'remote', 'hybrid', 'onsite'):
        raise ValueError('Format: any, remote, hybrid or onsite')
    if p['annual_min'] is not None and (not positive(p['annual_min']) or not re.fullmatch(r'[A-Z]{3}', p['currency'])):
        raise ValueError('Annual minimum requires a positive integer and a currency such as EUR')
    for key in ('roles', 'keywords'):
        if not isinstance(p[key], list) or not all(isinstance(term, str) and term.strip() for term in p[key]):
            raise ValueError(f'{key} must contain nonempty strings')
        p[key] = [term.strip() for term in p[key]]
    return p


def geo_rank(country, geography):
    """A positive hint is not work authorization. Unknown regions stay visible."""
    if not country:
        return 1
    label = geography.casefold().strip()
    country = country.casefold()
    if country in {part.strip() for part in re.split(r'[,;/|]', label)} or label in {'anywhere', 'worldwide', 'global', 'worldwide remote'}:
        return 2
    if country != 'usa' and country not in {'us', 'united states'} and label in {'usa', 'us only', 'united states', 'united states only'}:
        return 0
    if country not in {'uk', 'united kingdom'} and label in {'uk only', 'united kingdom only'}:
        return 0
    if country != 'canada' and label in {'canada', 'canada only'}:
        return 0
    if country in {'serbia', 'srbija', 'сербия'} and label in {'eu only', 'european union only'}:
        return 0
    return 1


def contains(terms, value):
    return any(re.search(r'(?<!\w)' + re.escape(term.casefold()) + r'(?!\w)', value.casefold()) for term in terms)


def select(jobs, p, seen):
    matches = []
    used = set(seen)
    for job in jobs:
        if job.key in used or (p['roles'] and not contains(p['roles'], job.title)):
            continue
        if p['format'] != 'any' and job.format not in {p['format'], 'unknown'}:
            continue
        geo = geo_rank(p['country'], job.geography)
        if not geo:
            continue
        if p['annual_min'] and job.currency == p['currency'] and job.annual_max is not None and job.annual_max < p['annual_min']:
            continue
        keyword = contains(p['keywords'], job.title + ' ' + job.excerpt)
        matches.append(((geo, keyword), job))
        used.add(job.key)
    matches.sort(key=lambda item: item[0], reverse=True)
    return [job for _, job in matches]


class Store:
    """One store per OS user. Not a shared-account authentication boundary."""
    def __init__(self, root=None):
        self.root = Path.home() / '.radar-family' if root is None else Path(root)

    def read(self, name, default):
        try:
            return json.loads((self.root / name).read_text(encoding='utf-8'))
        except FileNotFoundError:
            return default

    def write(self, name, data):
        self.root.mkdir(mode=0o700, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.root, delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write('\n')
            temporary.replace(self.root / name)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def get_profile(self):
        return profile(self.read('profile.json', DEFAULT))

    def history(self):
        items = self.read('seen.json', [])
        if not isinstance(items, list) or not all(isinstance(i, str) and ID.fullmatch(i) for i in items):
            raise ValueError('Invalid local history')
        return set(items)


def main(argv=None, store=None, sources=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    cfg = commands.add_parser('configure', help='edit your local criteria')
    cfg.add_argument('--country', help='English country name, e.g. Serbia; empty clears')
    cfg.add_argument('--format', choices=('any', 'remote', 'hybrid', 'onsite'))
    cfg.add_argument('--currency')
    cfg.add_argument('--annual-min', type=int, help='0 clears the minimum')
    cfg.add_argument('--roles', help='comma-separated title phrases; empty clears')
    cfg.add_argument('--keywords', help='comma-separated ranking hints; empty clears')
    commands.add_parser('profile')
    commands.add_parser('search', help='show listings without changing history')
    mark = commands.add_parser('seen', help='hide one listing in future searches')
    mark.add_argument('id')
    args = parser.parse_args(argv)
    store = Store() if store is None else store
    try:
        if args.action == 'configure':
            p = store.get_profile()
            for name in DEFAULT:
                value = getattr(args, name)
                if value is not None:
                    p[name] = ([x.strip() for x in value.split(',') if x.strip()] if name in ('roles', 'keywords')
                               else None if name == 'annual_min' and value == 0 else value)
            store.write('profile.json', profile(p))
        elif args.action == 'profile':
            print(json.dumps(store.get_profile(), ensure_ascii=False, indent=2))
        elif args.action == 'seen':
            if not ID.fullmatch(args.id):
                raise ValueError('Invalid job ID')
            store.write('seen.json', sorted(store.history() | {args.id}))
        else:
            p, seen = store.get_profile(), store.history()
            if not p['roles']:
                print('Set your role phrases first: configure --roles "Product Manager,Product Owner"', file=sys.stderr)
                return 2
            batches = []
            errors = 0
            for source in SOURCES if sources is None else sources:
                try:
                    batches.extend(source.fetch())
                except (OSError, ValueError):
                    errors += 1
            results = select(batches, p, seen)
            for job in results:
                salary = f'{job.annual_max} {job.currency}/year (reported)' if job.annual_max and job.currency else 'not comparable or not disclosed'
                geo = 'check eligibility in listing' if geo_rank(p['country'], job.geography) != 2 else 'location label matches; confirm eligibility'
                print(f'{job.key} | {job.title} — {job.company}\n{job.source} | {job.geography or "unspecified"} ({geo}) | {salary}\n{job.url}\n')
            print(f'Matches: {len(results)}; sources with errors: {errors}.')
            return int(bool(errors))
    except (OSError, ValueError):
        print('Check local profile/history format or permissions. No shared files changed.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
