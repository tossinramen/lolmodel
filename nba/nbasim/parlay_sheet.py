"""Spreadsheet of the safe parlays the picker would have made on both priced seasons (today's rules:
three starters' overs from one game, legs 1.10+, +100 to +150): the top pick of each day and every
game, leg by leg, with the profit at a stake and profit boost set on the Summary sheet.

    python -m nbasim.parlay_sheet      # -> nba/data/exports/safe_parlays_backtest.xlsx

2025-26's chances come from blends fit only on earlier days; 2024-25's from the live blend (fit on
2025-26, never on 2024-25).
"""
import sys

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties

from . import parlay as PL
from . import props_bt as B
from .parlay_rules import season_legs
from .parlay_test import CAT_NAME, EXPORT, SAFE, load_sims

OUT = EXPORT / "safe_parlays_backtest.xlsx"
FONT = "Arial"


def parlays(season):
    """One safe parlay per game and book (today's rules), leg by leg."""
    L = season_legs(season)
    L = L[(L.side == "Over") & (L.play >= PL.MIN_PLAY) & L.d.between(*PL.LEG_ODDS) & (L.p >= 0.3)]
    if PL.STARTERS_ONLY:
        L = L[L.starter == True]                                         # noqa: E712
    S = load_sims(L.game_id.unique())
    rows = []
    for (book, g), x in L.groupby(["book", "game_id"]):
        legs = [{"gid": g, "pid": r.pid, "n": r.name, "t": "", "cat": r.cat, "line": r.line, "o": int(round(r.price)),
                 "d": r.d, "p_fd": r.p_impl, "p": r.p, "hit": r.hit, "actual": r.actual,
                 "_hit": (S[g][r.pid][r.cat] > r.line) & S[g][r.pid]["on"], "_on": S[g][r.pid]["on"]}
                for r in x.itertuples()]
        par = PL.choose(PL.prune(legs), SAFE, same_game=True)
        if not par:
            continue
        r0 = x.iloc[0]
        row = {"season": season, "date": r0.date, "book": "FanDuel" if book == "fanduel" else "DraftKings",
               "game": f"{r0.away} @ {r0.home}", "american": PL.american(par["d"]), "decimal": round(par["d"], 3),
               "chance": round(par["p"], 4), "book_chance": round(1 / par["d"], 4),
               "result": "WIN" if all(lg["hit"] == 1 for lg in par["legs"]) else "LOSS"}
        for i, lg in enumerate(par["legs"], 1):
            row[f"leg{i}"] = f"{lg['n']} {lg['line'] + 0.5:g}+ {CAT_NAME[lg['cat']]}"
            row[f"leg{i}_odds"] = lg["o"]
            row[f"leg{i}_actual"] = int(lg["actual"])
            row[f"leg{i}_hit"] = "YES" if lg["hit"] == 1 else "NO"
        rows.append(row)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ workbook
COLS = [("Season", "season", 9), ("Date", "date", 11), ("Book", "book", 11), ("Game", "game", 12),
        ("Parlay odds", "american", 10), ("Decimal odds", "decimal", 10), ("Our chance", "chance", 10),
        ("Book's chance", "book_chance", 11)]
for i in (1, 2, 3):
    COLS += [(f"Leg {i}", f"leg{i}", 34), (f"Leg {i} odds", f"leg{i}_odds", 9), (f"Leg {i} actual", f"leg{i}_actual", 9),
             (f"Leg {i} hit", f"leg{i}_hit", 8)]
COLS += [("Result", "result", 8)]
HEAD = PatternFill("solid", start_color="D9D9D9")
INPUT = PatternFill("solid", start_color="FFFF00")
THIN = Border(bottom=Side(style="thin", color="999999"))


def font(**kw):
    return Font(name=FONT, **kw)


def picks_sheet(wb, title, df):
    ws = wb.create_sheet(title)
    n_data = len(COLS)
    extra = [("Profit, no boost ($)", 14), ("Profit, boosted ($)", 14), ("Running total, boosted ($)", 16)]
    for j, (h, _, w) in enumerate(COLS + [(h, None, w) for h, w in extra], 1):
        c = ws.cell(row=1, column=j, value=h)
        c.font, c.fill, c.border = font(bold=True), HEAD, THIN
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(j)].width = w
    letter = {k: get_column_letter(j) for j, (_, k, _) in enumerate(COLS, 1)}
    pc, bc, rc = (get_column_letter(n_data + k) for k in (1, 2, 3))
    for i, r in enumerate(df.itertuples(index=False), 2):
        for j, (_, k, _) in enumerate(COLS, 1):
            v = getattr(r, k)
            c = ws.cell(row=i, column=j, value=v.item() if hasattr(v, "item") else v)
            c.font = font(color="0000FF") if k in ("decimal",) else font()
            if k in ("american",) or k.endswith("_odds"):
                c.number_format = "+0;-0;0"
            elif k in ("chance", "book_chance"):
                c.number_format = "0.0%"
            elif k == "decimal":
                c.number_format = "0.000"
        res, dec, sea, book = letter["result"], letter["decimal"], letter["season"], letter["book"]
        f = {pc: f'=IF(${res}{i}="WIN",Summary!$B$4*(${dec}{i}-1),-Summary!$B$4)',
             bc: f'=IF(${res}{i}="WIN",Summary!$B$4*(${dec}{i}-1)*(1+Summary!$B$5),-Summary!$B$4)',
             rc: f"=SUMIFS(${bc}$2:{bc}{i},${sea}$2:{sea}{i},{sea}{i},${book}$2:{book}{i},{book}{i})"}
        for col, formula in f.items():
            c = ws[f"{col}{i}"]
            c.value, c.font, c.number_format = formula, font(), "$#,##0.00;($#,##0.00);-"
    ws.freeze_panes = "E2"
    ws.auto_filter.ref = f"A1:{rc}{len(df) + 1}"
    return {"res": letter["result"], "dec": letter["decimal"], "sea": letter["season"], "book": letter["book"],
            "profit": pc, "boosted": bc}


def summary_block(ws, top, sheet, refs, title, seasons):
    """Rows per season x book (and both seasons) with COUNTIFS / SUMIFS on the picks sheet."""
    q = f"'{sheet}'!"
    rng = lambda col: f"{q}${col}:${col}"
    ws.cell(row=top, column=1, value=title).font = font(bold=True, size=12)
    heads = ["Season", "Book", "Parlays", "Wins", "Hit rate", "Avg decimal odds", "Break-even hit rate (boosted)",
             "Profit, no boost ($)", "Profit, boosted ($)", "Return per bet, boosted"]
    for j, h in enumerate(heads, 1):
        c = ws.cell(row=top + 1, column=j, value=h)
        c.font, c.fill, c.border = font(bold=True), HEAD, THIN
        c.alignment = Alignment(wrap_text=True, vertical="center")
    r = top + 2
    for season in seasons + ["Both"]:
        for book in ("FanDuel", "DraftKings"):
            crit = f'{rng(refs["book"])},$B{r}' + ("" if season == "Both" else f',{rng(refs["sea"])},$A{r}')
            vals = [season, book,
                    f"=COUNTIFS({crit})",
                    f'=COUNTIFS({crit},{rng(refs["res"])},"WIN")',
                    f"=IF(C{r}>0,D{r}/C{r},0)",
                    f'=IFERROR(AVERAGEIFS({rng(refs["dec"])},{crit}),0)',
                    f"=IF(F{r}>1,1/(1+(F{r}-1)*(1+$B$5)),0)",
                    f'=SUMIFS({rng(refs["profit"])},{crit})',
                    f'=SUMIFS({rng(refs["boosted"])},{crit})',
                    f"=IF(C{r}>0,I{r}/(C{r}*$B$4),0)"]
            for j, v in enumerate(vals, 1):
                c = ws.cell(row=r, column=j, value=v)
                c.font = font(bold=season == "Both")
                c.number_format = {5: "0.0%", 6: "0.00", 7: "0.0%", 8: "$#,##0.00;($#,##0.00);-",
                                   9: "$#,##0.00;($#,##0.00);-", 10: "0.0%;(0.0%);-"}.get(j, "General")
            r += 1
    return r


def main():
    sys.stdout.reconfigure(errors="replace")
    seasons = ["2024-25", "2025-26"]
    G = pd.concat([parlays(s) for s in seasons], ignore_index=True).sort_values(["season", "book", "date", "game"])
    T = (G.loc[G.groupby(["season", "date", "book"]).chance.idxmax()]
         .sort_values(["season", "book", "date"]).reset_index(drop=True))
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.column_dimensions["A"].width = 30
    for col in "BCDEFGHIJ":
        ws.column_dimensions[col].width = 14
    ws["A1"] = "Safe parlays backtest: three starters' overs from one game, legs 1.10+, +100 to +150"
    ws["A1"].font = font(bold=True, size=13)
    ws["A2"] = "Edit the yellow cells; every profit figure recalculates."
    ws["A2"].font = font(italic=True)
    for row, (lab, val, fmt, note) in enumerate([
            ("Stake per parlay ($)", 10, "$#,##0.00", "Your bet size per parlay (example: $10)."),
            ("Profit boost", 0.5, "0%", "Applied to the winnings, as a profit boost does (you said 50%)."),
    ], 4):
        ws.cell(row=row, column=1, value=lab).font = font(bold=True)
        c = ws.cell(row=row, column=2, value=val)
        c.font, c.fill, c.number_format = font(color="0000FF"), INPUT, fmt
        ws.cell(row=row, column=3, value=note).font = font(italic=True, color="666666")
    refs_top = picks_sheet(wb, "Top pick per day", T)
    refs_all = picks_sheet(wb, "Every game", G)
    nxt = summary_block(ws, 7, "Top pick per day", refs_top, "ONE PARLAY A DAY (the day's most likely)", seasons)
    nxt = summary_block(ws, nxt + 1, "Every game", refs_all, "EVERY GAME (one parlay per game)", seasons)
    notes = [
        "Notes",
        "Odds are the three legs' prices multiplied; the book's own same-game price is usually a little lower.",
        "Only the days with historical prices are here: 12 game days of 2024-25 and 30 of 2025-26 (The Odds API).",
        "2025-26 chances come from blends fit only on earlier days; 2024-25 from the live model, never fit on it.",
        "Boosts usually cap the stake (often $25-$50) - set the stake above to what your boost allows.",
        "Leg hit = YES if his real stat beat the line; a parlay wins only if all three legs hit.",
    ]
    for k, t in enumerate(notes):
        c = ws.cell(row=nxt + 1 + k, column=1, value=t)
        c.font = font(bold=k == 0, italic=k > 0, color="000000" if k == 0 else "444444")
    wb.calculation = CalcProperties(fullCalcOnLoad=True)      # formulas compute when the file is opened
    wb.save(OUT)
    # the same numbers, computed here, for the console
    for lab, D in (("one a day", T), ("every game", G)):
        for (s, b), x in D.groupby(["season", "book"]):
            won = x.result == "WIN"
            boosted = np.where(won, 10 * (x.decimal - 1) * 1.5, -10).sum()
            print(f"  {lab:<10} {s} {b:<10} {won.sum():>3}/{len(x):<3} won  profit at $10 a bet, 50% boost: ${boosted:+.2f}")
    print(f"-> {OUT}")


if __name__ == "__main__":
    main()
