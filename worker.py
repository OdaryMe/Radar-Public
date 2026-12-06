"""Isolated Telegram webhook pilot. No polling, cron or local state."""
import hmac
import json
import re

from js import Object, Request, fetch as js_fetch
from pyodide.ffi import to_js
from workers import Response, WorkerEntrypoint

from radar_family import Jobicy, geo_rank, profile, select
from search_preferences import cloud_profile, LANG, ALIASES, values
from vacancy_sources import collect, shortlist
from search_pages import MORE, advance, paginate, remember
import beta_access as access
from beta_guide import GUIDE, GUIDE_BUTTON

ENDPOINT = 'https://jobicy.com/api/jobs?count=5&tag=product%20manager'
MAX_BODY = 32768
MENU = [['Мои вакансии', 'Настроить поиск'], ['Расширенный поиск', 'Помощь']]
REFRESH = 'Обновить подборку'
PROJECTS = 'Заказы и подработка'
MENU = MENU + [[PROJECTS], [GUIDE_BUTTON]]
FIELDS = {'Профессии': 'roles', 'Страна': 'country', 'Ключевые слова': 'keywords'}
HELP = 'Настрой профессии и страну через меню. Поиск показывает удалённые вакансии Jobicy. Допуск из твоей страны проверь в объявлении.'


def authorized(expected, header):
    return (isinstance(expected, str) and re.fullmatch(r'[A-Za-z0-9_-]{32,256}', expected)
            and isinstance(header, str) and len(header) == len(expected)
            and hmac.compare_digest(expected.encode(), header.encode()))


def telegram_id(value):
    return type(value) is int and 0 < value < 2**52


def private_message(update):
    msg = update.get('message')
    if not isinstance(msg, dict):
        return None
    user, chat = msg.get('from'), msg.get('chat')
    if not isinstance(user, dict) or not isinstance(chat, dict):
        return None
    uid, text = user.get('id'), msg.get('text')
    if (not telegram_id(uid) or not telegram_id(chat.get('id')) or chat.get('id') != uid
            or user.get('is_bot') is not False or chat.get('type') != 'private'
            or not isinstance(text, str) or not 0 < len(text) <= 500):
        return None
    return uid, text.strip()


async def native_get(url):
    options = to_js({'method': 'GET', 'redirect': 'manual'}, dict_converter=Object.fromEntries)
    return await js_fetch(Request.new(url, options))


async def expanded_search(criteria, getter=native_get):
    entries, counts = await collect(getter)
    selected = shortlist(entries, criteria)
    failed = sum(status != 200 for status, _ in counts)
    if not selected:
        return ['Нет совпадений в доступной выдаче.' + (' Часть источников недоступна.' if failed else '')]
    cards = []
    for job, contract, geo in selected:
        geography = job.geography if len(job.geography) <= 165 else 'Несколько стран — список в объявлении'
        mode = 'удалённо' if job.format == 'remote' else 'формат уточнить'
        salary = f'до {job.annual_max} {job.currency} в год' if job.annual_max and job.currency else 'не указана'
        card = (f'{job.title} — {job.company}\n{geography or "География не указана"} · {mode}\n{geo}\n'
                f'{contract + " · " if contract else ""}Зарплата: {salary}\nИсточник: {job.source}\n{job.url}')
        cards.append(card)
    return paginate(cards, ' '+'Часть источников недоступна.' if failed else '')



async def job_search(criteria, getter=native_get):
    try:
        response = await getter(ENDPOINT)
        status = int(response.status)
        if status != 200:
            print(f'jobicy stage=response http={status}')
            return 'Источник сейчас недоступен. Попробуй позже.'
        jobs = Jobicy.parse(json.loads(await response.text()))
        matches = select(jobs, criteria, set())[:4]
    except Exception:
        print('jobicy outcome=failed')
        return 'Источник сейчас недоступен. Попробуй позже.'
    if not matches:
        return 'В текущей выдаче нет подходящих вакансий.'
    cards = []
    for job in matches:
        geo = 'сверь условия найма' if geo_rank(criteria['country'], job.geography) == 2 else 'допуск не подтверждён'
        salary = f'до {job.annual_max} {job.currency} в год' if job.annual_max and job.currency else 'не указана'
        cards.append(f'{job.title} — {job.company}\n{job.geography or "География не указана"} · удалённо ({geo})\n'
                     f'Зарплата: {salary}\n{job.excerpt[:180]}\nИсточник: Jobicy\n{job.url}')
    return '\n\n'.join(cards)[:3900]


def response_body(uid, text, keyboard=MENU):
    # Telegram supports an inline Bot API call as the response to its webhook.
    return json.dumps({'method': 'sendMessage', 'chat_id': uid, 'text': text,
                       'reply_markup': ({'keyboard': [[{'text': label} for label in row] for row in keyboard],
                                         'resize_keyboard': True} if keyboard else {'remove_keyboard': True}),
                       'link_preview_options': {'is_disabled': True}}, ensure_ascii=False)


def statement(db, sql, *values):
    query = db.prepare(sql)
    return query.bind(*values) if values else query


async def commit_once(db, update_id, writes):
    # D1 batch is transactional. A duplicate primary key rolls back all writes.
    insert = statement(db, 'INSERT INTO pilot_update(id) VALUES (?)', update_id)
    try:
        await db.batch([insert, *writes])
    except Exception:
        if await statement(db, 'SELECT id FROM pilot_update WHERE id=?', update_id).first('id') == update_id:
            return False
        raise
    return True


async def plan(db, uid, text, admin, event, now):
    async def get(column):
        # Only these fixed columns are used below; user input is never substituted.
        return await statement(db, f'SELECT {column} FROM pilot_member WHERE uid=?', uid).first(column)

    member = None if uid == admin else await access.state(db, uid)
    status = 'legacy' if uid == admin else access.status(member, now)
    if status not in ('legacy', 'active'):
        if status in ('expired', 'revoked'):
            message = 'Срок тестового доступа истёк.' if status == 'expired' else 'Доступ отозван.'
            return [], f'{message} Обратись к администратору для нового одобрения. Номер заявки: {uid}. Настройки сохранены.', None, None
        if text == '/start':
            return ([statement(db, 'INSERT OR IGNORE INTO pilot_member(uid) VALUES (?)', uid)],
                    f'Заявка записана. Передай администратору номер {uid}. После одобрения снова отправь /start.', None, None)
        return [], 'Доступ пока не одобрен. Начни с /start.', None, None
    writes = [statement(db, 'INSERT OR IGNORE INTO pilot_member(uid,approved) VALUES (?,1)', uid)] if uid == admin else []
    criteria = cloud_profile(json.loads(await get('criteria') or '{}'))
    editing = await get('editing')
    parts = text.split()
    cmd = parts[0] if parts else ''
    if cmd in access.COMMANDS:
        if uid != admin:
            return [], 'Эта команда доступна только администратору.', MENU, None
        if cmd == '/users' and len(parts) == 1:
            return writes, await access.members(db, admin, now, 0), MENU, None
        if len(parts) != 2 or not re.fullmatch(r'[1-9][0-9]{0,15}', parts[1]) or not telegram_id(int(parts[1])):
            return writes, f'Используй {cmd} <номер заявки>. Первая страница списка: /users.', MENU, None
        target = int(parts[1])
        if cmd == '/users':
            return writes, await access.members(db, admin, now, target), MENU, None
        if target == admin:
            return writes, 'Нельзя изменить доступ администратора.', MENU, None
        writes.append(access.change(db, cmd[1:], target, admin, now, event))
        return writes, (cmd[1:], target), MENU, None
    if text == GUIDE_BUTTON:
        return writes, GUIDE, MENU, None
    if text == REFRESH:
        text = MENU[1][0]
    if text == PROJECTS:
        return writes, PROJECTS + ': Freelance.ru (email), YouDo (email/push).\nhttps://freelance.ru/task\nhttps://youdo.com/tasks-all-opened-all', MENU, None
    for command, field, lookup, example in (('/languages', 'languages', LANG, 'en,de'),
                                             ('/markets', 'markets', ALIASES, 'DE,AT,CH')):
        if text == command:
            return writes, f'{command} {example} | now: {", ".join(criteria[field]) or "-"}', MENU, None
        if text.startswith(command + ' '):
            try:
                criteria[field] = values(text[len(command):], lookup)
            except ValueError:
                return writes, f'{command} {example} | -', MENU, None
            writes.append(statement(db, 'UPDATE pilot_member SET criteria=?,editing=NULL WHERE uid=?',
                                    json.dumps(criteria, ensure_ascii=False), uid))
            return writes, f'{command}: {", ".join(criteria[field]) or "-"}', MENU, None
    if text == 'Настроить поиск':
        writes.append(statement(db, 'UPDATE pilot_member SET editing=NULL WHERE uid=?', uid))
        roles = ', '.join(criteria['roles']) or 'не заданы'
        words = ', '.join(criteria['keywords']) or 'не заданы'
        return writes, f'Профессии: {roles}\nСтрана: {criteria["country"] or "не задана"}\nКлючевые слова: {words}', [list(FIELDS), ['/languages', '/markets'], ['В меню']], None
    if text in FIELDS:
        writes.append(statement(db, 'UPDATE pilot_member SET editing=? WHERE uid=?', FIELDS[text], uid))
        return writes, 'Введи значение обычным сообщением (список — через запятую) или «-» для очистки.', [list(FIELDS), ['/languages', '/markets'], ['В меню']], None
    if text in ('/start', '/cancel', 'В меню', '/help', 'Помощь', 'Мои вакансии', '/search', 'Расширенный поиск'):
        writes.append(statement(db, 'UPDATE pilot_member SET editing=NULL WHERE uid=?', uid))
        if text in ('Мои вакансии', '/search', 'Расширенный поиск'):
            return writes, 'Сначала укажи хотя бы одну профессию.', MENU, criteria if criteria['roles'] else None
        if text == '/start' and status == 'active':
            return writes, f'Бесплатный тестовый доступ действует до {access.deadline(member[1])}. Выбери раздел меню.', MENU, None
        if text == '/start' and status == 'legacy' and uid != admin:
            return writes, 'У тебя постоянный доступ. Выбери раздел меню.', MENU, None
        return writes, HELP if text in ('/help', 'Помощь') else 'Выбери раздел меню.', MENU, None
    if editing in FIELDS.values() and not text.startswith('/'):
        if editing == 'country':
            criteria[editing] = '' if text == '-' else text
        else:
            criteria[editing] = [] if text == '-' else [part.strip() for part in text.split(',') if part.strip()]
        writes.append(statement(db, 'UPDATE pilot_member SET criteria=?,editing=NULL WHERE uid=?',
                                json.dumps(cloud_profile(criteria), ensure_ascii=False), uid))
        return writes, 'Настройка сохранена.', MENU, None
    return writes, 'Выбери раздел меню.', MENU, None


async def handle(request, env, search=job_search):
    if request.method != 'POST' or not re.search(r'^https://[^/]+/telegram/?$', str(request.url)):
        return Response('Not Found', status=404)
    expected = getattr(env, 'TELEGRAM_WEBHOOK_SECRET', None)
    if not authorized(expected, request.headers.get('X-Telegram-Bot-Api-Secret-Token')):
        print('webhook stage=auth outcome=rejected')
        return Response('Not Found', status=404)
    print('webhook stage=auth outcome=accepted')
    proof = getattr(env, 'TELEGRAM_ADMIN_PROOF', None)
    if not isinstance(proof, str) or not re.fullmatch(r'[0-9a-f]{64}', proof):
        print('webhook stage=config outcome=invalid_admin_proof')
        return Response('Unavailable', status=503)
    stage = 'length'
    try:
        length = request.headers.get('Content-Length')
        # Fetch returns a string for present headers and null for absent ones.
        if isinstance(length, str) and not re.fullmatch(r'[0-9]{1,16}', length):
            print('webhook stage=length outcome=invalid')
            return Response('Invalid', status=400)
        if isinstance(length, str) and int(length) > MAX_BODY:
            print('webhook stage=length outcome=too_large')
            return Response('Too Large', status=413)
        stage = 'body'
        raw = await request.text()
        if len(raw.encode()) > MAX_BODY:
            print('webhook stage=body outcome=too_large')
            return Response('Too Large', status=413)
        # Parsing locally keeps the byte cap without consuming the stream twice.
        stage = 'json'
        update = json.loads(raw)
    except Exception as exc:
        kind = type(exc).__name__
        if kind not in {'TypeError', 'AttributeError', 'ValueError', 'JSONDecodeError', 'JsException'}:
            kind = 'other'
        print(f'webhook stage={stage} outcome=failed type={kind}')
        return Response('Invalid', status=400)
    if not isinstance(update, dict) or not telegram_id(update.get('update_id')):
        print('webhook stage=payload outcome=invalid_update')
        return Response('Invalid', status=400)
    message = private_message(update)
    if message is None:
        print('webhook stage=payload outcome=ignored')
        return Response('OK')
    uid, text = message
    computed = hmac.new(expected.encode(), f'radar-admin:{uid}'.encode(), 'sha256').hexdigest()
    admin = uid if hmac.compare_digest(computed, proof) else None
    update_id = update['update_id']
    try:
        db = env.DB
        if await statement(db, 'SELECT id FROM pilot_update WHERE id=?', update_id).first('id') == update_id:
            print('webhook stage=storage outcome=duplicate')
            return Response('OK')
        now = access.now_seconds()
        writes, reply, keyboard, criteria = await plan(db, uid, text, admin, update_id, now)
        if not await commit_once(db, update_id, writes):
            return Response('OK')
        if isinstance(reply, tuple):
            action, target = reply
            reply = await access.result(db, action, target, admin, now, update_id)
        print('webhook stage=storage outcome=committed')
    except Exception:
        print('webhook stage=storage outcome=unavailable')
        return Response('Unavailable', status=503)
    if text == MORE and keyboard is not None:
        reply, has_more = await advance(db, uid)
        keyboard = MENU + ([[MORE, REFRESH]] if has_more else [[REFRESH]])
    elif criteria is not None:
        if text in (MENU[1][0], REFRESH):
            pages = await expanded_search(criteria)
            await remember(db, uid, pages)
            reply = pages[0]
            keyboard = MENU + ([[MORE, REFRESH]] if len(pages) > 1 else [[REFRESH]])
        else:
            reply = await search(criteria)
    result = Response(response_body(uid, reply, keyboard), headers={'Content-Type': 'application/json; charset=utf-8'})
    print('webhook stage=reply outcome=prepared')
    return result


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        candidate = request.method == 'POST' and str(request.url).endswith(('/telegram', '/telegram/'))
        try:
            response = await handle(request, self.env)
        except Exception:
            if candidate:
                print('webhook stage=complete outcome=exception http=503')
            return Response('Unavailable', status=503)
        if candidate and response.status != 404:
            print(f'webhook stage=complete outcome=returned http={int(response.status)}')
        return response
