#!/usr/bin/env python3
"""Per-player goals/assists by arena (regular championship by default).

Per-game player stats come from
    mtgame.ru/api/v1/hockey_statistic/?group_by=league_player&game_id=<id>&team_id=<team>
Player names are resolved once through /api/v1/league_player/<id>/ and cached
in league_players.json.

Usage:
    python player_arena.py 5337
    python player_arena.py 5337 --csv player_arena.csv
    python player_arena.py 5337 --all-rounds
"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from analyze_arena import load_sizes, size_of
from parse_hltr import API, build_rows, discover_tournament, fetch_games, fetch_rounds, get_json, parse_team_id, site_of

CACHE_FILE = Path(__file__).with_name("league_players.json")


def fetch_player_stats(game_id: int, team_id: int) -> list[dict]:
    rows = get_json(
        f"{API}/hockey_statistic/?group_by=league_player&game_id={game_id}"
        f"&team_id={team_id}&page=1&size=200"
    )
    return [r for r in rows if isinstance(r, dict)]


def load_cache() -> dict[str, str]:
    if CACHE_FILE.exists():
        try:
            return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def player_name(player_id: int, cache: dict[str, str]) -> str:
    key = str(player_id)
    if key in cache:
        return cache[key]
    try:
        data = get_json(f"{API}/league_player/{player_id}/")
    except Exception:
        cache[key] = f"#{player_id}"
        return cache[key]
    parts = [data.get("last_name"), data.get("first_name"), data.get("middle_name")]
    cache[key] = " ".join(p for p in parts if p) or f"#{player_id}"
    return cache[key]


def print_table(header: tuple, table: list[tuple]) -> None:
    widths = [max(len(str(h)), *(len(str(r[i])) for r in table)) for i, h in enumerate(header)]

    def line(values):
        return "  ".join(str(v).ljust(w) for v, w in zip(values, widths)).rstrip()

    print(line(header))
    print(line(["-" * w for w in widths]))
    for row in table:
        print(line(row))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="Per-player goals/assists by arena.")
    parser.add_argument("team", help="team page URL or numeric id")
    parser.add_argument("--tournament", type=int, help="tournament id (default: detected)")
    parser.add_argument("--league", type=int, default=12)
    parser.add_argument("--round", type=int, help="only this round id")
    parser.add_argument("--all-rounds", action="store_true", help="include other stages")
    parser.add_argument("--csv", metavar="PATH", help="write the long-format table to CSV")
    parser.add_argument("--min-points", type=int, default=1, help="hide players with fewer points (default 1)")
    args = parser.parse_args(argv)

    team_id = parse_team_id(args.team)
    tournament_id = args.tournament or discover_tournament(team_id, site_of(args.team))

    rounds = fetch_rounds(tournament_id)
    rows = build_rows(fetch_games(team_id, tournament_id, args.league), team_id, rounds)
    if args.round is not None:
        rows = [r for r in rows if r["round_id"] == args.round]
    elif not args.all_rounds:
        regular = [rid for rid, name in rounds.items() if "регуляр" in name.lower()]
        if regular:
            rows = [r for r in rows if r["round_id"] in regular]
    rows = [r for r in rows if r["status"] == "closed"]

    sizes = load_sizes()
    arenas = sorted(
        {(r["arena"], (size_of(r["arena"], sizes) or {}).get("length", 0),
          (size_of(r["arena"], sizes) or {}).get("width", 0)) for r in rows},
        key=lambda a: (a[1] * a[2], a[0]),
    )

    cache = load_cache()
    totals: dict[int, dict] = defaultdict(lambda: {"games": 0, "goals": 0, "assists": 0})
    by_arena: dict[tuple[int, str], dict] = defaultdict(lambda: {"games": 0, "goals": 0, "assists": 0})

    for row in rows:
        for p in fetch_player_stats(row["game_id"], team_id):
            pid = p["league_player_id"]
            goals = int(p.get("goals") or 0)
            assists = int(p.get("assists") or 0)
            for bucket in (totals[pid], by_arena[(pid, row["arena"])]):
                bucket["games"] += 1
                bucket["goals"] += goals
                bucket["assists"] += assists

    names = {pid: player_name(pid, cache) for pid in totals}
    CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")

    points = {pid: t["goals"] + t["assists"] for pid, t in totals.items()}
    order = sorted(totals, key=lambda pid: (-points[pid], -totals[pid]["goals"], names[pid]))

    print(f"Матчей: {len(rows)} · игроков с протоколами: {len(totals)}\n")

    print("=== Игроки: всего ===")
    print_table(
        ("Игрок", "И", "Голы", "Передачи", "Очки"),
        [(names[pid], totals[pid]["games"], totals[pid]["goals"], totals[pid]["assists"], points[pid])
         for pid in order],
    )

    shown = [pid for pid in order if points[pid] >= args.min_points]
    if shown:
        print("\n=== Очки по аренам: голы+передачи (в скобках — за игру) ===")
        header = ("Игрок",) + tuple(f"{a[0].replace('ЛД ', '')} ({a[1]}×{a[2]})" for a in arenas) + ("Всего",)
        table = []
        for pid in shown:
            cells = []
            for arena, _, _ in arenas:
                b = by_arena.get((pid, arena))
                if b and b["games"]:
                    goals, assists = b["goals"], b["assists"]
                    if goals == 0 and assists == 0:
                        cells.append("0+0")
                    else:
                        cells.append(
                            f"{goals}+{assists} ({goals / b['games']:.2f}+{assists / b['games']:.2f})"
                        )
                else:
                    cells.append("—")
            table.append((names[pid], *cells, points[pid]))
        print_table(header, table)
        print("в ячейке: абсолютные голы+передачи, в скобках — в среднем за его игру на арене; «Всего» — очки")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["player_id", "player", "arena", "length", "width", "games", "goals", "assists",
                             "points", "goals_pg", "assists_pg", "points_pg"])
            for pid in order:
                for arena, length, width in arenas:
                    b = by_arena.get((pid, arena))
                    if not b or not b["games"]:
                        continue
                    writer.writerow([pid, names[pid], arena, length, width, b["games"],
                                     b["goals"], b["assists"], b["goals"] + b["assists"],
                                     round(b["goals"] / b["games"], 2),
                                     round(b["assists"] / b["games"], 2),
                                     round((b["goals"] + b["assists"]) / b["games"], 2)])
        print(f"\nCSV: {args.csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
