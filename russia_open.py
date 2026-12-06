"""Independent read-only open-data adapter; never copies contact information."""
from datetime import date
from urllib.parse import urlencode

from radar_family import positive
from additional_feeds import entry

BASE = 'https://opendata.trudvsem.ru/api/v1/vacancies?'
SEARCHES = ('Product Manager', 'маркетолог', 'подработка')


def parse(body):
    if not isinstance(body, dict) or str(body.get('status')) != '200':
        raise ValueError('invalid open data response')
    rows = (body.get('results') or {}).get('vacancies')
    if rows is None and (body.get('meta') or {}).get('total') in (0, '0'):
        return []
    if not isinstance(rows, list):
        raise ValueError('missing vacancies')
    result = []
    for wrapper in rows[:20]:
        r = wrapper.get('vacancy') if isinstance(wrapper, dict) else None
        if not isinstance(r, dict):
            continue
        try:
            if not 0 <= (date.today() - date.fromisoformat(r['creation-date'])).days <= 30:
                continue
        except (KeyError, ValueError, TypeError):
            continue
        company, region = r.get('company'), r.get('region')
        company = company if isinstance(company, dict) else {}
        region = region if isinstance(region, dict) else {}
        title = r.get('job-name')
        if not isinstance(title, str) or any(t in title.casefold() for t in ('военнослужащ', 'служба по контракту', 'военный контракт')):
            continue
        duty = r.get('duty')
        text = (' '.join(x for x in (r.get('schedule'), duty) if isinstance(x, str))).casefold()
        remote = any(x in text for x in ('удалённая работа','удаленная работа','дистанционная работа','удалённый формат','удаленный формат'))
        remote = remote and not any(x in text for x in ('не предусмотрена','не рассматривается','офисный формат'))
        row = entry('Работа России · открытые данные', company.get('name') or 'Работодатель не указан', title,
                    region.get('name'), 'remote' if remote else 'unknown', r.get('vac_url'), 'trudvsem.ru', r.get('employment'))
        if row:
            result.append(row)
    return result


def open_sources():
    return tuple((BASE + urlencode({'text': q, 'limit': 20, 'offset': 0}), parse) for q in SEARCHES)
