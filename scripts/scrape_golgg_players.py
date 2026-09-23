"""Scrape all-time champion pools for every player gol.gg knows about.

Two stages, both cached to disk so a run can be interrupted and resumed:

  1. the player list  -> data/golgg_players.json           {id: name}
  2. each player page -> data/golgg_player_champions.json  {id: {...}}

Stage 2 is the slow one (~2.2k pages), so every player is written to the cache
as it lands. Re-running skips anything already cached; --refresh re-fetches.

The champion table is rendered client-side, so a plain HTTP fetch returns only
the filter dropdown - this has to drive a real browser. The table is located by
its header text (CHAMPION / NB GAMES / WIN RATE / KDA) rather than by index,
because gol.gg ships ~44 tables per page and the position is not stable.

`scraped_at` is recorded in the cache. build_player_champions.py uses it as the
cut for layering newer games on top, so nothing gets double counted.

Run:  python scripts/scrape_golgg_players.py
      python scripts/scrape_golgg_players.py --limit 25      # smoke test
      python scripts/scrape_golgg_players.py --refresh       # ignore cache
      python scripts/scrape_golgg_players.py --concurrency 4
"""
import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys

from playwright.async_api import async_playwright

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
PLAYERS_JSON = os.path.join(DATA, "golgg_players.json")
CHAMPS_JSON = os.path.join(DATA, "golgg_player_champions.json")

LIST_URL = "https://gol.gg/players/list/season-ALL/split-ALL/tournament-ALL/"
PLAYER_URL = "https://gol.gg/players/player-stats/{pid}/season-ALL/split-ALL/tournament-ALL/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

WANTED_HEADER = ("champion", "nb games", "win rate")


def norm_champ_key(name):
    return re.sub(r"[^a-z]", "", str(name or "").lower())


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False)
    os.replace(tmp, path)


async def fetch_player_list(browser):
    page = await browser.new_page(user_agent=UA)
    try:
        await page.goto(LIST_URL, wait_until="networkidle", timeout=120_000)
        await page.wait_for_timeout(3000)
        pairs = await page.eval_on_selector_all(
            'a[href*="player-stats/"]',
            "els => els.map(e => [e.getAttribute('href'), e.textContent.trim()])")
    finally:
        await page.close()
    out = {}
    for href, txt in pairs:
        m = re.search(r"player-stats/(\d+)/", href or "")
        if m and txt:
            out[m.group(1)] = txt
    return out


async def scrape_one(page, pid):
    """Return {champ_key: {name, games, wins, winrate, kda}} for one player."""
    await page.goto(PLAYER_URL.format(pid=pid), wait_until="networkidle",
                    timeout=90_000)
    await page.wait_for_timeout(600)

    tables = await page.query_selector_all("table")
    for tbl in tables:
        rows = await tbl.query_selector_all("tr")
        if len(rows) < 2:
            continue
        head = [(await c.inner_text()).strip().lower()
                for c in await rows[0].query_selector_all("th, td")]
        if len(head) < 3 or tuple(head[:3]) != WANTED_HEADER:
            continue

        champs = {}
        for row in rows[1:]:
            cells = [(await c.inner_text()).strip()
                     for c in await row.query_selector_all("td")]
            if len(cells) < 3 or not cells[1].isdigit():
                continue
            name = cells[0]
            key = norm_champ_key(name)
            if not key:
                continue
            games = int(cells[1])
            wr = None
            m = re.search(r"([\d.]+)\s*%", cells[2])
            if m:
                wr = float(m.group(1)) / 100.0
            kda = None
            for c in cells[3:]:
                m = re.fullmatch(r"[\d.]+", c)
                if m:
                    kda = float(c)
                    break
            champs[key] = {
                "name": name,
                "games": games,
                # gol.gg only publishes a rounded percentage; recover the win
                # count from it so later arithmetic stays in whole games.
                "wins": None if wr is None else int(round(wr * games)),
                "winrate": wr,
                "kda": kda,
            }
        return champs
    return None          # no champion table on the page


async def worker(name, browser, queue, cache, stats, lock):
    page = await browser.new_page(user_agent=UA)
    try:
        while True:
            try:
                pid = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            for attempt in (1, 2, 3):
                try:
                    champs = await scrape_one(page, pid)
                    async with lock:
                        if champs is None:
                            cache[pid] = {}
                            stats["empty"] += 1
                        else:
                            cache[pid] = champs
                            stats["ok"] += 1
                        stats["done"] += 1
                        if stats["done"] % 25 == 0:
                            save_json(CHAMPS_JSON, {"scraped_at": stats["scraped_at"],
                                                    "players": cache})
                            print(f"  {stats['done']}/{stats['total']} "
                                  f"ok={stats['ok']} empty={stats['empty']} "
                                  f"failed={stats['failed']}", flush=True)
                    break
                except Exception as exc:
                    if attempt == 3:
                        async with lock:
                            stats["failed"] += 1
                            stats["done"] += 1
                            stats["errors"].append(f"{pid}: {type(exc).__name__}")
                    else:
                        await asyncio.sleep(1.5 * attempt)
            await asyncio.sleep(0.25)          # be polite between pages
    finally:
        await page.close()


async def main_async(args):
    cache_blob = load_json(CHAMPS_JSON, {})
    cache = cache_blob.get("players", {}) if isinstance(cache_blob, dict) else {}
    if args.refresh:
        cache = {}

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)

        players = load_json(PLAYERS_JSON, None)
        if players is None or args.refresh_list:
            print("fetching player list ...")
            players = await fetch_player_list(browser)
            save_json(PLAYERS_JSON, players)
        print(f"players known to gol.gg: {len(players)}")

        todo = [pid for pid in players if pid not in cache]
        if args.limit:
            todo = todo[:args.limit]
        print(f"already cached: {len(cache)}   to fetch: {len(todo)}")

        if todo:
            queue = asyncio.Queue()
            for pid in todo:
                queue.put_nowait(pid)
            stats = {"done": 0, "ok": 0, "empty": 0, "failed": 0,
                     "total": len(todo), "errors": [],
                     "scraped_at": dt.datetime.now(dt.timezone.utc)
                                     .strftime("%Y-%m-%d %H:%M:%S")}
            lock = asyncio.Lock()
            await asyncio.gather(*[
                worker(f"w{i}", browser, queue, cache, stats, lock)
                for i in range(args.concurrency)])
            print(f"\ndone: ok={stats['ok']} empty={stats['empty']} "
                  f"failed={stats['failed']}")
            if stats["errors"]:
                print("first errors:", stats["errors"][:10])
            scraped_at = stats["scraped_at"]
        else:
            scraped_at = (cache_blob.get("scraped_at")
                          if isinstance(cache_blob, dict) else None)

        await browser.close()

    save_json(CHAMPS_JSON, {"scraped_at": scraped_at, "players": cache})
    tot_games = sum(c.get("games", 0) for p in cache.values() for c in p.values())
    print(f"\nwrote {CHAMPS_JSON}")
    print(f"  players with champion data: {sum(1 for v in cache.values() if v)}")
    print(f"  champion rows: {sum(len(v) for v in cache.values())}")
    print(f"  total games represented: {tot_games}")
    print(f"  scraped_at: {scraped_at}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0,
                    help="only fetch this many uncached players (smoke test)")
    ap.add_argument("--concurrency", type=int, default=5)
    ap.add_argument("--refresh", action="store_true",
                    help="ignore the per-player cache and refetch everything")
    ap.add_argument("--refresh-list", action="store_true",
                    help="refetch the player list even if cached")
    args = ap.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
