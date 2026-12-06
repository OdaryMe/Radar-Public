"""Per-user snapshot pagination; source requests are not repeated when paging."""
import json
from datetime import datetime, timezone
from time import time

MORE = 'Показать ещё'
TTL = 900


def paginate(cards, banner=''):
    groups, batch, size = [], [], 0
    for card in cards:
        if batch and (len(batch) == 6 or size + len(card) + 2 > 3500):
            groups.append(batch)
            batch, size = [], 0
        batch.append(card)
        size += len(card) + 2
    if batch:
        groups.append(batch)
    total = len(groups)
    stamp = datetime.now(timezone.utc).strftime('%d.%m.%Y %H:%M UTC')
    return [f'Совпадений: {len(cards)}. Страница {i}/{total}.{banner}\nДанные получены: {stamp}.\n\n' + '\n\n'.join(group)
            for i, group in enumerate(groups, 1)]


async def remember(db, uid, pages):
    if len(pages) <= 1:
        await db.prepare('DELETE FROM pilot_search_page WHERE owner=?').bind(uid).run()
        return
    await db.prepare('''INSERT INTO pilot_search_page(owner,pages,page_count,next_index,expires_at) VALUES (?,?,?,1,?)
        ON CONFLICT(owner) DO UPDATE SET pages=excluded.pages,page_count=excluded.page_count,next_index=1,expires_at=excluded.expires_at''').bind(
        uid, json.dumps(pages, ensure_ascii=False), len(pages), int(time()) + TTL).run()


async def advance(db, uid):
    raw = await db.prepare('''UPDATE pilot_search_page SET next_index=next_index+1
        WHERE owner=? AND expires_at>? AND next_index<page_count
        RETURNING json_array(next_index-1, pages) AS result''').bind(uid, int(time())).first('result')
    if not isinstance(raw, str):
        return 'Все страницы просмотрены или подборка устарела. Нажми «Расширенный поиск».', False
    index, encoded = json.loads(raw)
    pages = json.loads(encoded)
    return pages[index], index + 1 < len(pages)
