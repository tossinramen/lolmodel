# ---------------------------------------------------------------- League ML (lolmodel draft model)
# /draft: anyone in LOL_CHANNEL_ID types a draft and gets the model's read + recommended units.
# lol_live_draft_loop: when a live pro game's draft is done (lolesports feed), the same read is posted there.
# The model runs on the lolmodel site (serve.py behind /api); this bot only makes HTTP calls.

LOL_CHANNEL_ID = int(os.getenv("LOL_CHANNEL_ID", "1573034191254331412"))
LOL_API_BASE = os.getenv("LOL_API_BASE", "https://lolmodel.vercel.app/api").rstrip("/")
LOL_LIVE_POSTS_FILE = "lol_live_posts.json"
LOLESPORTS_API = "https://esports-api.lolesports.com/persisted/gw"
LOLESPORTS_FEED = "https://feed.lolesports.com/livestats/v1"
LOLESPORTS_KEY = os.getenv("LOLESPORTS_KEY", "0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z")   # public site key
LOL_UNIT_USD = 1000

_lol_cache: dict = {"teams": ([], 0.0), "champs": ({}, 0.0)}


async def _lol_get(url: str, headers: dict | None = None, timeout: int = 20):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
        async with s.get(url, headers=headers or {}) as r:
            if r.status != 200:
                return None
            return await r.json(content_type=None)


async def _lol_predict(body: dict) -> dict:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=40)) as s:
        async with s.post(f"{LOL_API_BASE}/predict", json=body) as r:
            r.raise_for_status()
            return await r.json(content_type=None)


async def _lol_teams() -> list[str]:
    teams, at = _lol_cache["teams"]
    if not teams or asyncio.get_running_loop().time() - at > 3600:
        got = await _lol_get(f"{LOL_API_BASE}/teams")
        if got:
            _lol_cache["teams"] = (list(got), asyncio.get_running_loop().time())
    return _lol_cache["teams"][0]


async def _lol_champs() -> dict[str, str]:
    """Riot champion id (e.g. "MonkeyKing") -> display name ("Wukong"), from Data Dragon."""
    champs, at = _lol_cache["champs"]
    if not champs or asyncio.get_running_loop().time() - at > 86400:
        versions = await _lol_get("https://ddragon.leagueoflegends.com/api/versions.json")
        if versions:
            data = await _lol_get(f"https://ddragon.leagueoflegends.com/cdn/{versions[0]}/data/en_US/champion.json")
            if data:
                _lol_cache["champs"] = ({c["id"]: c["name"] for c in data["data"].values()},
                                        asyncio.get_running_loop().time())
    return _lol_cache["champs"][0]


def _lol_units(p_blue: float) -> tuple[str, float, int]:
    """Same tiers as the site: 50-55% 1u, 55-60% 2u, 60-65% 3u, 65-70% 4u, 70%+ 5u."""
    side = "blue" if p_blue >= 0.5 else "red"
    conf = max(p_blue, 1 - p_blue)
    units = 5 if conf >= .70 else 4 if conf >= .65 else 3 if conf >= .60 else 2 if conf >= .55 else 1
    return side, conf, units


def build_lol_embed(blue_team: str, red_team: str, blue: list[str], red: list[str], pred: dict,
                    game_label: str = "", league: str = "") -> discord.Embed:
    pd, pt = float(pred["draftOnly"]), float(pred["withTeam"])
    side, conf, units = _lol_units(pd)
    pick = blue_team if side == "blue" else red_team
    title = f"{blue_team} vs {red_team}" + (f" | {game_label}" if game_label else "")
    e = discord.Embed(
        title=title,
        description=(f"**Recommended bet: {pick} to win**\n"
                     f"**{units}u** (${units * LOL_UNIT_USD:,}) | draft model {100 * conf:.1f}%"),
        colour=0x0AC8B9 if side == "blue" else 0xE84057,
    )
    e.add_field(name="Draft only", value=f"🔵 {blue_team} {100 * pd:.1f}%\n🔴 {red_team} {100 * (1 - pd):.1f}%")
    e.add_field(name="With team strength", value=f"🔵 {blue_team} {100 * pt:.1f}%\n🔴 {red_team} {100 * (1 - pt):.1f}%")
    e.add_field(name="Draft", value=f"🔵 {', '.join(blue)}\n🔴 {', '.join(red)}", inline=False)
    e.set_footer(text=(f"{league} | " if league else "") + "League ML | units from the draft-only model: "
                      "50-55% 1u ... 70%+ 5u, 1u = $1,000")
    return e


async def _autocomplete_team(interaction: discord.Interaction, current: str) -> list[Choice[str]]:
    cur = current.lower()
    teams = [t for t in await _lol_teams() if cur in t.lower()]
    teams.sort(key=lambda t: (not t.lower().startswith(cur), t))
    return [Choice(name=t[:100], value=t[:100]) for t in teams[:25]]


async def _autocomplete_champ(interaction: discord.Interaction, current: str) -> list[Choice[str]]:
    cur = "".join(c for c in current.lower() if c.isalnum())
    names = sorted(set((await _lol_champs()).values()))
    key = lambda n: "".join(c for c in n.lower() if c.isalnum())
    hits = [n for n in names if cur in key(n)]
    hits.sort(key=lambda n: (not key(n).startswith(cur), n))
    return [Choice(name=n, value=n) for n in hits[:25]]


_CHAMP_PARAMS = ["blue_top", "blue_jungle", "blue_mid", "blue_bot", "blue_support",
                 "red_top", "red_jungle", "red_mid", "red_bot", "red_support"]


@bot.tree.command(name="draft", description="League ML: win chance + recommended units for a pro draft")
@app_commands.guilds(discord.Object(VERITAS_GUILD_ID))
@app_commands.describe(blue_team="Blue side team", red_team="Red side team",
                       game="Game number in the series (default 1)",
                       blue_wins="Blue team's wins so far in the series", red_wins="Red team's wins so far")
@app_commands.autocomplete(blue_team=_autocomplete_team, red_team=_autocomplete_team,
                           **{p: _autocomplete_champ for p in _CHAMP_PARAMS})
async def lol_draft(interaction: discord.Interaction, blue_team: str, red_team: str,
                    blue_top: str, blue_jungle: str, blue_mid: str, blue_bot: str, blue_support: str,
                    red_top: str, red_jungle: str, red_mid: str, red_bot: str, red_support: str,
                    game: Range[int, 1, 5] = 1, blue_wins: Range[int, 0, 2] = 0, red_wins: Range[int, 0, 2] = 0):
    if interaction.channel_id != LOL_CHANNEL_ID:
        return await interaction.response.send_message(f"❌ Use this in <#{LOL_CHANNEL_ID}>.", ephemeral=True)
    await interaction.response.defer()
    blue = [blue_top, blue_jungle, blue_mid, blue_bot, blue_support]
    red = [red_top, red_jungle, red_mid, red_bot, red_support]
    prev = None if blue_wins + red_wins == 0 else "blue" if red_wins == 0 else "red" if blue_wins == 0 else None
    try:
        pred = await _lol_predict({"blue": blue, "red": red, "blueTeam": blue_team, "redTeam": red_team,
                                   "gameNum": game, "seriesScore": blue_wins - red_wins, "prevWinner": prev})
    except Exception as exc:
        log.error("League /draft predict failed: %s", exc)
        return await interaction.followup.send("❌ The model didn't answer. Try again in a minute.")
    rt = pred.get("resolvedTeams") or {}
    label = f"Game {game}" + (f", series {blue_wins}-{red_wins}" if blue_wins + red_wins else "")
    await interaction.followup.send(embed=build_lol_embed(rt.get("blue") or blue_team, rt.get("red") or red_team,
                                                          blue, red, pred, label))


def _load_lol_live() -> dict:
    try:
        with open(LOL_LIVE_POSTS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _save_lol_live(posted: dict) -> None:
    cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=7)).isoformat()
    posted = {k: v for k, v in posted.items() if v >= cutoff}
    tmp = LOL_LIVE_POSTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(posted, f, indent=1)
    os.replace(tmp, LOL_LIVE_POSTS_FILE)


@tasks.loop(minutes=1)
async def lol_live_draft_loop() -> None:
    """Post the model's read once per live pro game, as soon as the feed shows both drafts."""
    try:
        hdr = {"x-api-key": LOLESPORTS_KEY}
        live = await _lol_get(f"{LOLESPORTS_API}/getLive?hl=en-US", hdr)
        events = [e for e in ((live or {}).get("data", {}).get("schedule", {}).get("events") or [])
                  if e.get("match") and e.get("type", "match") == "match"]
        if not events:
            return
        posted = _load_lol_live()
        champs = None
        for ev in events:
            det = await _lol_get(f"{LOLESPORTS_API}/getEventDetails?hl=en-US&id={ev['match']['id']}", hdr)
            match = ((det or {}).get("data", {}).get("event") or {}).get("match") or {}
            teams = match.get("teams") or []
            for g in match.get("games") or []:
                if g.get("state") != "inProgress" or str(g.get("id")) in posted:
                    continue
                win = await _lol_get(f"{LOLESPORTS_FEED}/window/{g['id']}")
                meta = (win or {}).get("gameMetadata")
                if not meta:
                    continue
                bm, rm = meta["blueTeamMetadata"], meta["redTeamMetadata"]
                if len(bm.get("participantMetadata", [])) != 5 or len(rm.get("participantMetadata", [])) != 5:
                    continue
                champs = champs or await _lol_champs()
                order = {"top": 0, "jungle": 1, "mid": 2, "bottom": 3, "support": 4}
                side_champs = lambda m: [champs.get(p["championId"], p["championId"]) for p in
                                         sorted(m["participantMetadata"], key=lambda p: order.get(p.get("role"), 9))]
                blue, red = side_champs(bm), side_champs(rm)
                team = lambda tid: next((t for t in teams if str(t.get("id")) == str(tid)), {})
                bt, rtm = team(bm.get("esportsTeamId")), team(rm.get("esportsTeamId"))
                bw = int((bt.get("result") or {}).get("gameWins") or 0)
                rw = int((rtm.get("result") or {}).get("gameWins") or 0)
                gnum = int(g.get("number") or bw + rw + 1)
                prev = None if bw + rw == 0 else "blue" if rw == 0 else "red" if bw == 0 else None
                pred = await _lol_predict({"blue": blue, "red": red, "blueTeam": bt.get("name"),
                                           "redTeam": rtm.get("name"), "gameNum": gnum,
                                           "seriesScore": bw - rw, "prevWinner": prev})
                rt = pred.get("resolvedTeams") or {}
                bo = (match.get("strategy") or {}).get("count")
                label = f"Game {gnum}" + (f" of Bo{bo}" if bo else "") + (f", series {bw}-{rw}" if bw + rw else "")
                channel = bot.get_channel(LOL_CHANNEL_ID) or await bot.fetch_channel(LOL_CHANNEL_ID)
                await channel.send(embed=build_lol_embed(rt.get("blue") or bt.get("name", "Blue"),
                                                         rt.get("red") or rtm.get("name", "Red"), blue, red, pred,
                                                         label, (ev.get("league") or {}).get("name", "")))
                posted[str(g["id"])] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                _save_lol_live(posted)
    except Exception as exc:
        log.error("League live draft loop failed: %s", exc)
