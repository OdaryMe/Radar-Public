"""Independent read-only feed adapters; never send saved profile fields to sources."""
import asyncio
import hashlib
import json
from time import time
from urllib.parse import urlsplit

from radar_family import Job, Jobicy, clean, positive, select, geo_rank

from employer_registry import board_sources
from russia_open import open_sources
from search_preferences import matching_roles, market_label

JOBICY = 'https://jobicy.com/api/jobs?count=20&tag=product%20manager,product%20owner'
HIMALAYAS = 'https://himalayas.app/jobs/api/search?q=product%20manager&country=RS'
JETBRAINS = 'https://boards-api.greenhouse.io/v1/boards/jetbrains/jobs'
RS = {'rs', 'serbia', 'srbija', 'сербия', 'србија'}


def https_domain(value, domains):
    if not isinstance(value, str) or len(value) > 600 or any(ord(c) <= 32 for c in value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme == 'https' and url.netloc in domains and bool(url.path)
    except ValueError:
        return False


def rows(body):
    if not isinstance(body, dict) or not isinstance(body.get('jobs'), list):
        raise ValueError('schema')
    return body['jobs'][:200]


def himalayas(body, now=None):
    out = []
    for r in rows(body):
        if not isinstance(r, dict):
            continue
        link, guid = r.get('applicationLink'), r.get('guid')
        title, company = clean(r.get('title')), clean(r.get('companyName'))
        if not title or not company or not all(https_domain(u, {'himalayas.app'}) for u in (link, guid)):
            continue
        expiry = r.get('expiryDate')
        if type(expiry) is not int or expiry <= (time() if now is None else now):
            continue
        locations = r.get('locationRestrictions')
        zones = r.get('timezoneRestrictions')
        countries = [clean(x, 50) for x in locations[:80] if clean(x, 50)] if isinstance(locations, list) else []
        # A missing or ambiguous list is not proof of worldwide eligibility.
        region = ', '.join(countries) or ('Часовые пояса ограничены' if zones else 'География не указана')
        maximum = positive(r.get('maxSalary')) if r.get('salaryPeriod') == 'annual' else None
        key = hashlib.sha256(guid.encode()).hexdigest()[:32]
        job = Job(f'himalayas:{key}', 'Himalayas', title, company, region, 'remote', link,
                  clean(r.get('currency'), 3).upper(), maximum, clean(r.get('excerpt'), 180))
        out.append((job, tuple(countries), tuple(zones) if isinstance(zones, list) else (), clean(r.get('employmentType'), 40)))
    return out


def greenhouse(body):
    out = []
    for r in rows(body):
        if not isinstance(r, dict):
            continue
        title, link, key = clean(r.get('title')), r.get('absolute_url'), positive(r.get('id'))
        if not title or not key or not https_domain(link, {'job-boards.eu.greenhouse.io', 'job-boards.greenhouse.io', 'boards.greenhouse.io'}):
            continue
        location = r.get('location')
        geo = clean(location.get('name'), 180) if isinstance(location, dict) else ''
        # Multiple locations can include both an office and a different remote country.
        mode = 'remote' if ';' not in geo and geo.casefold().startswith(('remote', 'home based')) else 'unknown'
        out.append((Job(f'greenhouse:{key}', 'JetBrains · Greenhouse', title, 'JetBrains', geo, mode, link), (), (), ''))
    return out


SOURCES = ((JOBICY, lambda body: [(job, (), (), '') for job in Jobicy.parse(body)]),
           (HIMALAYAS, himalayas), (HIMALAYAS + '&page=2', himalayas),
           *board_sources(), *open_sources())


async def collect(getter):
    slots = asyncio.Semaphore(5)
    async def one(url, parser):
        try:
            async with slots:
                reply = await getter(url)
                status = int(reply.status)
                if status != 200:
                    return [], (status, 0)
                raw = await reply.text()
            if len(raw) > 2_000_000:
                raise ValueError('oversize')
            found = parser(json.loads(raw))
            return found, (200, len(found))
        except Exception:
            return [], (0, 0)
    batches = await asyncio.gather(*(one(url, parser) for url, parser in SOURCES))
    return [item for found, _ in batches for item in found], [stat for _, stat in batches]


def shortlist(entries, criteria):
    criteria = criteria | {'roles': matching_roles(criteria)}
    country = criteria['country'].casefold()
    eligible = []
    for job, countries, zones, contract in entries:
        names = {x.casefold() for x in countries}
        local = (bool(names & RS) if country in RS else country in names) if country else False
        market = market_label(criteria, job.geography)
        if country and countries and not local and not market:
            # Himalayas documents this list as an authoritative set of eligible countries.
            continue
        if country in RS and zones and 1 not in zones and not market:
            continue
        alias = 'Serbia' if country in RS else criteria['country']
        if job not in select([job], criteria | {'country': alias}, set()):
            continue
        location = job.geography.casefold()
        city = country in RS and any(x in location for x in ('belgrade', 'beograd', 'serbia', 'srbija'))
        rank = 3 if local else 2 if market or city or geo_rank(alias, job.geography) == 2 else 1
        status = ('Сербия явно указана в фильтре источника' if local and country in RS else
                  'Страна явно указана в фильтре источника' if local else
                  market if market else
                  'Есть подходящая геометка; проверь условия' if rank == 2 else 'Допуск не подтверждён')
        eligible.append((rank, job, contract, status))
    eligible.sort(key=lambda x: x[0], reverse=True)
    seen_ids, seen_urls, result = set(), set(), []
    for _, job, contract, status in eligible:
        parsed = urlsplit(job.url)
        key = (parsed.netloc.casefold(), parsed.path.rstrip('/'), next((part for part in parsed.query.split('&') if part.startswith('gh_jid=')), ''))
        if job.key in seen_ids or key in seen_urls:
            continue
        seen_ids.add(job.key)
        seen_urls.add(key)
        result.append((job, contract, status))
    return result
