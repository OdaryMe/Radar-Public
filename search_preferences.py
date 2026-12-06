"""Optional cloud profile extensions. Never sent to a vacancy source."""
from radar_family import profile, contains

LANGUAGES = 'Языки'
MARKETS = 'Страны поиска'
LANG = {'de': 'de', 'deutsch': 'de', 'german': 'de', 'немецкий': 'de',
        'en': 'en', 'english': 'en', 'английский': 'en',
        'ru': 'ru', 'russian': 'ru', 'русский': 'ru',
        'sr': 'sr', 'serbian': 'sr', 'сербский': 'sr'}
COUNTRIES = {
    'de': ('Germany', 'Deutschland', 'Германия'),
    'at': ('Austria', 'Österreich', 'Австрия'),
    'ch': ('Switzerland', 'Schweiz', 'Suisse', 'Svizzera', 'Швейцария'),
    'rs': ('Serbia', 'Srbija', 'Сербия'),
}
ALIASES = {alias.casefold(): key for key, names in COUNTRIES.items() for alias in (key, *names)}
PM = ('Product Manager', 'Product Owner', 'Product Lead', 'Head of Product')
GERMAN_PM = ('Produktmanager', 'Produktmanagerin', 'Produktmanager:innen',
             'Produktmanagement', 'Produktverantwortlicher', 'Produktverantwortliche')


def cloud_profile(raw):
    data = dict(raw)
    extra = {key: data.pop(key, []) for key in ('languages', 'markets')}
    return profile(data) | extra


def values(text, lookup):
    if text.strip() == '-':
        return []
    parts = [part.strip().casefold() for part in text.split(',')]
    if not parts or any(part not in lookup for part in parts):
        raise ValueError('unsupported option')
    return list(dict.fromkeys(lookup[part] for part in parts))


def matching_roles(criteria):
    terms = criteria['roles']
    if 'de' in criteria.get('languages', ()) and any(contains(PM, x) for x in terms):
        return list(dict.fromkeys([*terms, *GERMAN_PM]))
    return terms


def market_label(criteria, geography):
    for key in criteria.get('markets', ()):
        names = COUNTRIES.get(key, ())
        if names and contains(names, geography):
            return f'Страна поиска: {names[-1]}; право на работу уточнить'
    return ''
