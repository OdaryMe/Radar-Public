"""Access control for the family beta; no scheduler or external calls."""
import json
from datetime import datetime, timedelta, timezone
from time import time

CAPACITY = 15
TRIAL = 7 * 86400
ACTIVE = 'approved=1 AND (access_until IS NULL OR access_until>?)'
COMMANDS = {'/approve', '/permanent', '/temporary', '/extend', '/revoke', '/users'}
MSK = timezone(timedelta(hours=3))


def now_seconds():
    return int(time())


def deadline(value):
    return datetime.fromtimestamp(value, MSK).strftime('%d.%m.%Y %H:%M:%S МСК')


async def state(db, uid):
    raw = await db.prepare('SELECT json_array(approved,access_until,access_event) AS data FROM pilot_member WHERE uid=?').bind(uid).first('data')
    return json.loads(raw) if isinstance(raw, str) else None


def status(row, now):
    if row is None:
        return 'missing'
    approved, until, _ = row
    if not approved:
        return 'revoked' if until is not None else 'pending'
    if until is None:
        return 'legacy'  # Includes newly granted permanent access.
    return 'active' if until > now else 'expired'


def change(db, action, uid, admin, now, event):
    if action == 'approve':
        sql = f'''UPDATE pilot_member SET approved=1,access_until=?,access_event=?,editing=NULL
            WHERE uid=? AND uid<>? AND (approved=0 OR access_until<=?)
            AND (SELECT COUNT(*) FROM pilot_member WHERE uid<>? AND {ACTIVE})<?'''
        return db.prepare(sql).bind(now + TRIAL, event, uid, admin, now, admin, now, CAPACITY)
    if action == 'revoke':
        sql = f'''UPDATE pilot_member SET approved=0,access_until=COALESCE(access_until,0),access_event=?,editing=NULL
            WHERE uid=? AND uid<>? AND {ACTIVE}'''
        return db.prepare(sql).bind(event, uid, admin, now)
    if action == 'extend':
        return db.prepare('''UPDATE pilot_member SET access_until=access_until+?,access_event=?
            WHERE uid=? AND uid<>? AND approved=1 AND access_until>?''').bind(TRIAL, event, uid, admin, now)
    if action not in ('temporary', 'permanent'):
        raise ValueError('unknown access action')
    until = None if action == 'permanent' else now + TRIAL
    sql = f'''UPDATE pilot_member SET approved=1,access_until=?,access_event=?,editing=NULL
        WHERE uid=? AND uid<>? AND (({ACTIVE}) OR
            (SELECT COUNT(*) FROM pilot_member WHERE uid<>? AND {ACTIVE})<?)'''
    return db.prepare(sql).bind(until, event, uid, admin, now, admin, now, CAPACITY)


async def active_count(db, admin, now):
    return await db.prepare(f'SELECT COUNT(*) AS n FROM pilot_member WHERE uid<>? AND {ACTIVE}').bind(admin, now).first('n')


async def result(db, action, uid, admin, now, event):
    row = await state(db, uid)
    code = status(row, now)
    if code == 'missing':
        return 'Заявка не найдена. Участнику нужно отправить /start.'
    if row[2] == event:
        if code == 'revoked':
            return 'Доступ отозван. Настройки участника сохранены.'
        if code == 'legacy':
            return 'Постоянный доступ выдан. Настройки участника сохранены.'
        if code == 'active':
            return f'Временный доступ действует до {deadline(row[1])}. Попроси участника отправить /start.'
    if action == 'revoke':
        return 'У участника нет действующего доступа. Настройки не изменены.'
    if action == 'extend':
        return 'Продлить можно только действующий временный доступ. Для истёкшего доступа используй /approve.'
    if action == 'approve' and code in ('active', 'legacy'):
        suffix = f' до {deadline(row[1])}' if code == 'active' else ' без даты окончания'
        return f'Доступ уже действует{suffix}. Срок не изменён.'
    if await active_count(db, admin, now) >= CAPACITY:
        return f'Доступ не выдан: заняты все {CAPACITY} мест. Попробуй после освобождения места.'
    return 'Доступ не выдан. Проверь статус через /users.'


async def members(db, admin, now, after):
    raw = await db.prepare('''SELECT json_group_array(json_array(uid,approved,access_until)) AS data
        FROM (SELECT uid,approved,access_until FROM pilot_member WHERE uid<>? AND uid>? ORDER BY uid LIMIT 13)''').bind(admin, after).first('data')
    rows = json.loads(raw) if isinstance(raw, str) else []
    n = await active_count(db, admin, now)
    lines = [f'Активных участников: {n}/{CAPACITY}. Администратор не учитывается.']
    if not rows:
        lines.append('На этой странице участников нет.')
    labels = {'pending':'ожидает одобрения', 'legacy':'постоянный',
              'active':'временный', 'revoked':'отозван', 'expired':'истёк'}
    for uid, approved, until in rows[:12]:
        code = status((approved, until, None), now)
        suffix = (f'; окончание: {deadline(until)}' if code in ('active', 'expired') else
                  f'; прежнее окончание: {deadline(until)}' if code == 'revoked' and until else '')
        lines.append(f'{uid} — {labels[code]}{suffix}')
    if len(rows) > 12:
        lines.append(f'Следующая страница: /users {rows[11][0]}')
    return '\n'.join(lines)
