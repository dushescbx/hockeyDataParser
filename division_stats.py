#!/usr/bin/env python3
"""Power-play / penalty-kill table for every team of a team's division.

All closed games of the team's tournament (season/division) are pulled from
mtgame.ru, each game's event log is parsed for both sides with
special_teams.parse_game, and the totals are aggregated per team.

Usage:
    python division_stats.py https://shlmos.ru/team/5320
    python division_stats.py 5337 --csv division.csv --html division.html
"""

from __future__ import annotations

import argparse
import csv
import html
import sys
from collections import defaultdict
from pathlib import Path

from parse_hltr import API, discover_tournament, get_json, parse_team_id, site_of
from special_teams import (
    PENALTY_MINUTES,
    PENALTY_TYPE_ORDER,
    fetch_game_stats,
    fetch_logs,
    fetch_team_map,
    fmt_pct,
    parse_game,
    parse_penalties,
    pct,
    print_table,
)

STAT_KEYS = (
    "pp_goals", "pp_opps", "pp_shots", "pp_sog",
    "pk_goals_against", "pk_opps", "pk_shots_against", "pk_sog_against",
    "sh_goals_for", "sh_goals_against",
)


def fetch_tournament_games(tournament_id: int) -> list[dict]:
    games: list[dict] = []
    page = 1
    while True:
        batch = get_json(f"{API}/tournament/{tournament_id}/games/?page={page}&size=200")
        if not isinstance(batch, list) or not batch:
            break
        games.extend(batch)
        if len(batch) < 200:
            break
        page += 1
    return games


def fetch_team_meta(tournament_id: int) -> dict[int, dict]:
    """team_id -> {name, group} from the tournament's team list."""
    try:
        data = get_json(f"{API}/tournament/{tournament_id}/teams/?page=1&size=200")
    except Exception:
        return {}
    if isinstance(data, dict):
        data = data.get("results") or []
    meta = {}
    for idx, row in enumerate(data):
        team = row.get("team") or {}
        if team.get("id") is not None:
            meta[team["id"]] = {
                "name": team.get("name", ""),
                "group": (row.get("group") or {}).get("name"),
                "order": idx,
            }
    return meta


def new_bucket() -> dict:
    b = {k: 0 for k in STAT_KEYS}
    b.update({"games": 0, "wins": 0, "draws": 0, "losses": 0, "gf": 0, "ga": 0, "pim": 0})
    for penalty_type in PENALTY_TYPE_ORDER:
        b[penalty_type] = 0
    return b


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="Division-wide special teams table.")
    parser.add_argument("team", help="any team URL/id of the division")
    parser.add_argument("--tournament", type=int, help="tournament id (default: detected)")
    parser.add_argument("--csv", metavar="PATH", help="write the table to CSV")
    parser.add_argument("--html", metavar="PATH", help="write a styled HTML table")
    parser.add_argument(
        "--penalties",
        action="store_true",
        help="show team minor/major penalties, totals and per match",
    )
    args = parser.parse_args(argv)

    team_id = parse_team_id(args.team)
    site = site_of(args.team)
    tournament_id = args.tournament or discover_tournament(team_id, site)
    if not tournament_id:
        print("Cannot detect tournament; pass --tournament", file=sys.stderr)
        return 1

    meta = fetch_team_meta(tournament_id)
    games = [g for g in fetch_tournament_games(tournament_id) if g.get("status") == "closed"]
    if not games:
        print("No closed games in tournament.")
        return 1

    stats: dict[int, dict] = defaultdict(new_bucket)

    for game in games:
        gid = game["id"]
        home_id = game["team_id"]
        away_id = game["competitor_team_id"]
        for tid in (home_id, away_id):
            if tid not in meta:
                t = game.get("team") if tid == home_id else game.get("competitor_team")
                meta[tid] = {"name": (t or {}).get("name", str(tid)), "group": None}

        hs, as_ = game.get("team_score") or 0, game.get("competitor_team_score") or 0
        for tid, gf, ga in ((home_id, hs, as_), (away_id, as_, hs)):
            b = stats[tid]
            b["games"] += 1
            b["gf"] += gf
            b["ga"] += ga
            if gf > ga:
                b["wins"] += 1
            elif gf < ga:
                b["losses"] += 1
            else:
                b["draws"] += 1

        logs = fetch_logs(gid)
        if logs is None:
            print(f"warning: no event logs for game {gid} ({home_id} vs {away_id})", file=sys.stderr)
            continue
        team_map = fetch_team_map(gid)
        game_stats = fetch_game_stats(gid)
        penalty_counts = {}
        if args.penalties:
            for tid in (home_id, away_id):
                penalty_counts[tid] = parse_penalties(logs, team_map, tid)[0]
        for tid in (home_id, away_id):
            parsed = parse_game(logs, team_map, tid)
            for key in STAT_KEYS:
                stats[tid][key] += parsed.get(key, 0)
            if args.penalties:
                for penalty_type in PENALTY_TYPE_ORDER:
                    stats[tid][penalty_type] += penalty_counts[tid].get(penalty_type, 0)
            own = game_stats.get(tid) or {}
            stats[tid]["pim"] += int(own.get("penalty_minutes") or 0)

    rows = []
    for tid, b in stats.items():
        points = 2 * b["wins"] + b["draws"]
        pp_pct = pct(b["pp_goals"], b["pp_opps"])
        pk_pct = pct(b["pk_opps"] - b["pk_goals_against"], b["pk_opps"])
        pk_save = pct(b["pk_sog_against"] - b["pk_goals_against"], b["pk_sog_against"])
        pp_shot = pct(b["pp_goals"], b["pp_shots"])
        rows.append({
            "team_id": tid,
            "team": meta.get(tid, {}).get("name", str(tid)),
            "group": meta.get(tid, {}).get("group") or "",
            **b,
            "points": points,
            "gd": b["gf"] - b["ga"],
            "pp_pct": pp_pct,
            "pp_shot_pct": pp_shot,
            "pk_pct": pk_pct,
            "pk_save_pct": pk_save,
            "net_special": b["pp_goals"] + b["sh_goals_for"] - b["pk_goals_against"] - b["sh_goals_against"],
        })
    rows.sort(key=lambda r: (meta.get(r["team_id"], {}).get("order", 10 ** 6), -r["points"], -r["gd"], r["team"]))

    def _metric_key(value, opps):
        return (-(value if value is not None else -1.0), -opps)

    pp_sorted = sorted(rows, key=lambda r: (_metric_key(r["pp_pct"], r["pp_opps"]), r["team"]))
    pk_sorted = sorted(rows, key=lambda r: (_metric_key(r["pk_pct"], r["pk_opps"]), r["team"]))

    pp_header = ("#", "Команда", "И", "В-Н-П", "О", "PP голы", "PP попытки", "PP%", "Проп. в больш.")
    pp_table = []
    for i, r in enumerate(pp_sorted, 1):
        pp_table.append((
            i, r["team"], r["games"], f"{r['wins']}-{r['draws']}-{r['losses']}", r["points"],
            r["pp_goals"], r["pp_opps"], fmt_pct(r["pp_pct"]), r["sh_goals_against"],
        ))

    pk_header = ("#", "Команда", "И", "В-Н-П", "О", "PK пропущено", "PK попытки", "PK%",
                 "Сейвы PK%", "SHG", "PIM")
    pk_table = []
    for i, r in enumerate(pk_sorted, 1):
        pk_table.append((
            i, r["team"], r["games"], f"{r['wins']}-{r['draws']}-{r['losses']}", r["points"],
            r["pk_goals_against"], r["pk_opps"], fmt_pct(r["pk_pct"]), fmt_pct(r["pk_save_pct"]),
            r["sh_goals_for"], r["pim"],
        ))

    print(f"Дивизион: турнир {tournament_id} · матчей: {len(games)} · команд: {len(rows)}\n")
    print("=== Большинство (PP) ===")
    print_table(pp_header, pp_table)
    print("\n=== Меньшинство (PK) ===")
    print_table(pk_header, pk_table)
    if args.penalties:
        penalty_table = []
        for i, r in enumerate(rows, 1):
            total = sum(r[penalty_type] for penalty_type in PENALTY_TYPE_ORDER)
            total_minutes = sum(
                r[penalty_type] * PENALTY_MINUTES[penalty_type]
                for penalty_type in PENALTY_TYPE_ORDER
            )
            per_game = f"{total / r['games']:.2f}" if r["games"] else "—"
            minutes_per_game = f"{total_minutes / r['games']:.2f}" if r["games"] else "—"
            penalty_table.append((
                i,
                r["group"] or "—",
                r["team"],
                r["games"],
                *(r[penalty_type] for penalty_type in PENALTY_TYPE_ORDER),
                total,
                per_game,
                total_minutes,
                minutes_per_game,
            ))
        print("\n=== Штрафы команд (minor_penalty, major_penalty) ===")
        print_table(
            ("#", "Дивизион", "Команда", "И", *PENALTY_TYPE_ORDER,
             "Всего", "За матч", "Минуты", "Мин/матч"),
            penalty_table,
        )
    print("PP% — голы в большинстве / попытки большинства; Проп. в больш. — пропущенные шайбы при нашем "
          "большинстве (голы соперника в меньшинстве).\n"
          "PK% — (попытки меньшинства − пропущено) / попытки; Сейвы PK% — отражённые броски в меньшинстве; "
          "SHG — голы в меньшинстве; PIM — штрафные минуты.\n"
          "Каждая таблица отсортирована по своей реализации (при равенстве — по числу попыток).")

    if args.csv:
        fields = ["rank", "team_id", "team", "group", "games", "wins", "draws", "losses", "points",
                  "gf", "ga", "gd", "pp_goals", "pp_opps", "pp_pct",
                  "pk_goals_against", "pk_opps", "pk_pct", "pk_shots_against",
                  "pk_sog_against", "pk_save_pct", "sh_goals_for", "sh_goals_against", "pim",
                  "net_special"]
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields)
            writer.writeheader()
            for i, r in enumerate(rows, 1):
                rec = {k: r.get(k) for k in fields}
                rec["rank"] = i
                for k in ("pp_pct", "pk_pct", "pk_save_pct"):
                    rec[k] = round(r[k], 1) if r[k] is not None else ""
                writer.writerow(rec)
        print(f"\nCSV: {args.csv}")

    if args.html:
        def cell(v):
            return html.escape(str(v))

        def render_table(header_, table_, sorted_rows):
            head = "".join(f"<th>{cell(h)}</th>" for h in header_)
            body = []
            for i, (row, r) in enumerate(zip(table_, sorted_rows), 1):
                cls = "highlight" if r["team_id"] == team_id else ("alt" if i % 2 == 0 else "")
                tds = "".join(
                    f'<td class="num">{cell(v)}</td>' if j != 1 else f'<td class="team">{cell(v)}</td>'
                    for j, v in enumerate(row)
                )
                body.append(f'<tr class="{cls}">{tds}</tr>')
            return f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'

        pp_html = render_table(pp_header, pp_table, pp_sorted)
        pk_html = render_table(pk_header, pk_table, pk_sorted)
        page = f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><title>Спецбригады дивизиона — турнир {tournament_id}</title>
<style>
body{{font-family:Inter,Segoe UI,Arial,sans-serif;background:#f4f5f8;color:#1c1e26;margin:0;padding:28px}}
h1{{font-size:20px;margin:0 0 4px}} h2{{font-size:16px;margin:26px 0 8px}}
p.sub{{color:#6b7280;margin:0 0 8px;font-size:13px}}
table{{border-collapse:collapse;width:100%;max-width:1050px;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 14px #0001;font-size:13px}}
th{{background:#1f2937;color:#fff;padding:9px 8px;text-align:center;font-weight:600;white-space:nowrap}}
td{{padding:8px;border-bottom:1px solid #eef0f4;text-align:center;white-space:nowrap}}
td.team{{text-align:left;font-weight:600}} tr.alt td{{background:#fafbfc}}
tr.highlight td{{background:#fff4d6;font-weight:700}}
.note{{color:#6b7280;font-size:12px;margin-top:14px;max-width:1050px}}
</style>
<h1>Спецбригады дивизиона · турнир {tournament_id}</h1>
<p class="sub">Матчей: {len(games)} · команд: {len(rows)} · выделена команда-запрос (id {team_id}) · сортировка внутри каждой таблицы — по её реализации</p>
<h2>Большинство (PP)</h2>
{pp_html}
<h2>Меньшинство (PK)</h2>
{pk_html}
<p class="note">PP% — голы в большинстве / попытки большинства · Проп. в больш. — пропущенные шайбы при нашем большинстве (голы соперника в меньшинстве).<br>
PK% — (попытки меньшинства − пропущено) / попытки · Сейвы PK% — отражённые броски в меньшинстве · SHG — голы в меньшинстве · PIM — штрафные минуты.</p>
</html>"""
        Path(args.html).write_text(page, encoding="utf-8")
        print(f"HTML: {args.html}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
