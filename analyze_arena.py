#!/usr/bin/env python3
"""Does rink size relate to the team's results?

Joins match results (default: the regular championship) with the physical
dimensions of each arena from arena_sizes.json, then reports:

  * record, goals, shots, shots on target, shooting % and save % per arena;
  * the same aggregated by small vs large rink;
  * Pearson correlation of rink area with goal difference and with wins,
    with a permutation p-value;
  * an exact test of the win-rate difference between small and large rinks.

Usage:
    python analyze_arena.py 5337
    python analyze_arena.py https://hltr.ru/teams/5337 --csv arena_stats.csv
    python analyze_arena.py 5337 --all-rounds
"""

import argparse
import csv
import json
import random
import sys
from collections import defaultdict
from math import comb, sqrt
from pathlib import Path

from parse_hltr import (
    API,
    build_rows,
    discover_tournament,
    fetch_games,
    fetch_rounds,
    get_json,
    parse_team_id,
    site_of,
)

SIZES_FILE = Path(__file__).with_name("arena_sizes.json")
LARGE_AREA = 1600  # m², splits 56×26 rinks from 58×28 / 60×30
_STAT_CACHE: dict[int, dict] = {}


def fetch_game_stats(game_id: int) -> dict:
    """team_id -> per-game hockey stats (shots, shots_on_goal, goals, ...)."""
    if game_id not in _STAT_CACHE:
        try:
            rows = get_json(f"{API}/hockey_statistic/?group_by=team&game_id={game_id}")
            _STAT_CACHE[game_id] = {r["team_id"]: r for r in rows if isinstance(r, dict)}
        except Exception:
            _STAT_CACHE[game_id] = {}
    return _STAT_CACHE[game_id]


def load_sizes() -> dict:
    with open(SIZES_FILE, encoding="utf-8") as fh:
        return json.load(fh)


def size_of(arena: str, sizes: dict) -> dict | None:
    if arena in sizes:
        return sizes[arena]
    arena_l = arena.lower()
    for key, value in sizes.items():
        key_l = key.lower()
        if arena_l.startswith(key_l) or key_l.startswith(arena_l):
            return value
    return None


def game_numbers(row: dict) -> tuple[int, int]:
    if row["is_home"]:
        return row["home_score"], row["away_score"]
    return row["away_score"], row["home_score"]


def summarize(rows: list[dict]) -> dict:
    wins = sum(r["result"] == "победа" for r in rows)
    draws = sum(r["result"] == "ничья" for r in rows)
    losses = sum(r["result"] == "поражение" for r in rows)
    gf = sum(game_numbers(r)[0] for r in rows)
    ga = sum(game_numbers(r)[1] for r in rows)
    played = wins + draws + losses

    mine = [r.get("_team_stats") or {} for r in rows]
    theirs = [r.get("_opp_stats") or {} for r in rows]
    shots = sum(s.get("shots") or 0 for s in mine)
    sog = sum(s.get("shots_on_goal") or 0 for s in mine)
    shots_against = sum(s.get("shots") or 0 for s in theirs)
    sog_against = sum(s.get("shots_on_goal") or 0 for s in theirs)
    has_shots = any(mine) or any(theirs)

    return {
        "games": played,
        "home_games": sum(bool(r["is_home"]) for r in rows),
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "win_pct": 100 * wins / played if played else 0,
        "gf": gf,
        "ga": ga,
        "gd": gf - ga,
        "gd_per_game": (gf - ga) / played if played else 0,
        "gf_pg": gf / played if played else 0,
        "ga_pg": ga / played if played else 0,
        "has_shots": has_shots,
        "shots": shots,
        "sog": sog,
        "shots_against": shots_against,
        "sog_against": sog_against,
        "shots_per_game": shots / played if played else 0,
        "shots_against_pg": shots_against / played if played else 0,
        "sog_per_game": sog / played if played else 0,
        "sog_against_pg": sog_against / played if played else 0,
        "shooting_pct": 100 * gf / shots if shots else 0,
        "save_pct": 100 * (shots_against - ga) / shots_against if shots_against else 0,
        "gf_ratio": gf / ga if ga else 0,
        "shots_ratio": shots / shots_against if shots_against else 0,
        "sog_ratio": sog / sog_against if sog_against else 0,
    }


def pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sqrt(sum((x - mx) ** 2 for x in xs))
    vy = sqrt(sum((y - my) ** 2 for y in ys))
    return cov / (vx * vy) if vx and vy else 0.0


def permutation_p(xs: list[float], ys: list[float], iters: int = 20000) -> float:
    """Two-sided p-value for |r| by shuffling ys."""
    observed = abs(pearson(xs, ys))
    rng = random.Random(42)
    shuffled = list(ys)
    hits = 0
    for _ in range(iters):
        rng.shuffle(shuffled)
        if abs(pearson(xs, shuffled)) >= observed - 1e-12:
            hits += 1
    return (hits + 1) / (iters + 1)


def exact_win_p(wins: list[int], is_large: list[bool]) -> float:
    """Two-sided exact p for the split of wins between large and small rinks."""
    n = len(wins)
    n_large = sum(is_large)
    total_wins = sum(wins)
    observed = sum(w for w, big in zip(wins, is_large) if big)

    def prob(k: int) -> float:
        if k < 0 or k > n_large or total_wins - k < 0 or total_wins - k > n - n_large:
            return 0.0
        return comb(n_large, k) * comb(n - n_large, total_wins - k) / comb(n, total_wins)

    p_obs = prob(observed)
    return min(1.0, sum(prob(k) for k in range(n_large + 1) if prob(k) <= p_obs + 1e-12))


def print_arena_table(rows_sized: list[tuple[dict, dict]]) -> None:
    groups = defaultdict(list)
    for row, size in rows_sized:
        groups[(row["arena"], size["length"], size["width"])].append(row)

    header = ("Арена", "Размер", "м²", "И", "В-Н-П", "В%", "Голы/игра", "Броски/игра",
              "В створ/игра", "Реализ.", "±/игра")
    table = []
    for (arena, length, width), rows in sorted(groups.items(), key=lambda kv: kv[0][1] * kv[0][2]):
        s = summarize(rows)
        table.append(
            (
                arena,
                f"{length}×{width}",
                length * width,
                s["games"],
                f"{s['wins']}-{s['draws']}-{s['losses']}",
                f"{s['win_pct']:.0f}%",
                f"{s['gf_pg']:.1f}",
                f"{s['shots_per_game']:.1f}" if s["has_shots"] else "—",
                f"{s['sog_per_game']:.1f}" if s["has_shots"] else "—",
                f"{s['shooting_pct']:.1f}%" if s["has_shots"] else "—",
                f"{s['gd_per_game']:+.1f}",
            )
        )
    widths = [max(len(str(h)), *(len(str(r[i])) for r in table)) for i, h in enumerate(header)]

    def line(values):
        return "  ".join(str(v).ljust(w) for v, w in zip(values, widths)).rstrip()

    print(line(header))
    print(line(["-" * w for w in widths]))
    for row in table:
        print(line(row))


def print_split(rows_sized: list[tuple[dict, dict]]) -> None:
    small = [r for r, s in rows_sized if s["length"] * s["width"] < LARGE_AREA]
    large = [r for r, s in rows_sized if s["length"] * s["width"] >= LARGE_AREA]

    header = ("Группа", "И", "В-Н-П", "В%", "Голы/игра", "Броски/игра", "В створ/игра",
              "Реализ.", "±/игра")
    table = []
    for label, rows in (("Малый лед (<1600 м²)", small), ("Крупный лед (≥1600 м²)", large)):
        s = summarize(rows)
        table.append(
            (
                label,
                s["games"],
                f"{s['wins']}-{s['draws']}-{s['losses']}",
                f"{s['win_pct']:.0f}%",
                f"{s['gf_pg']:.1f}",
                f"{s['shots_per_game']:.1f}" if s["has_shots"] else "—",
                f"{s['sog_per_game']:.1f}" if s["has_shots"] else "—",
                f"{s['shooting_pct']:.1f}%" if s["has_shots"] else "—",
                f"{s['gd_per_game']:+.1f}",
            )
        )
    widths = [max(len(str(h)), *(len(str(r[i])) for r in table)) for i, h in enumerate(header)]

    def line(values):
        return "  ".join(str(v).ljust(w) for v, w in zip(values, widths)).rstrip()

    print(line(header))
    print(line(["-" * w for w in widths]))
    for row in table:
        print(line(row))
    return small, large


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="Rink size vs team results.")
    parser.add_argument("team", help="team page URL or numeric id")
    parser.add_argument("--tournament", type=int, help="tournament id (default: detected from the team page)")
    parser.add_argument("--league", type=int, default=12, help="league id (default: 12)")
    parser.add_argument("--round", type=int, help="only this round id")
    parser.add_argument("--all-rounds", action="store_true", help="every round, not just the regular championship")
    parser.add_argument("--csv", metavar="PATH", help="write the per-arena table to CSV")
    parser.add_argument("--per-game", action="store_true", help="also print shots for every match")
    parser.add_argument("--no-shots", action="store_true", help="skip fetching per-game shot statistics")
    args = parser.parse_args(argv)

    team_id = parse_team_id(args.team)
    tournament_id = args.tournament or discover_tournament(team_id, site_of(args.team))

    rows = build_rows(fetch_games(team_id, tournament_id, args.league), team_id,
                      fetch_rounds(tournament_id))
    if args.round is not None:
        rows = [r for r in rows if r["round_id"] == args.round]
    elif not args.all_rounds:
        rounds = fetch_rounds(tournament_id)
        regular = [rid for rid, name in rounds.items() if "регуляр" in name.lower()]
        if regular:
            rows = [r for r in rows if r["round_id"] in regular]
    rows = [r for r in rows if r["status"] == "closed"]

    if not args.no_shots:
        for row in rows:
            game_stats = fetch_game_stats(row["game_id"])
            row["_team_stats"] = game_stats.get(team_id)
            row["_opp_stats"] = next(
                (v for k, v in game_stats.items() if k != team_id), None
            )

    sizes = load_sizes()
    rows_sized, missing = [], []
    for row in rows:
        size = size_of(row["arena"], sizes)
        if size is None:
            missing.append(row["arena"])
        else:
            rows_sized.append((row, size))

    if not rows_sized:
        print("No matches with a known arena size.")
        return 1

    print(f"Матчей с известным размером арены: {len(rows_sized)}\n")

    if args.per_game and rows:
        header = ("Дата", "Арена", "Соперник", "Счёт (мы:они)", "Броски", "В створ")
        table = []
        for row in sorted(rows, key=lambda r: (r["date"], r["time"])):
            mine = row.get("_team_stats") or {}
            opponent = row["away"] if row["is_home"] else row["home"]
            table.append(
                (
                    row["date"],
                    row["arena"],
                    opponent,
                    f"{game_numbers(row)[0]}:{game_numbers(row)[1]}",
                    int(mine.get("shots") or 0),
                    int(mine.get("shots_on_goal") or 0),
                )
            )
        widths = [max(len(str(h)), *(len(str(r[i])) for r in table)) for i, h in enumerate(header)]

        def line(values):
            return "  ".join(str(v).ljust(w) for v, w in zip(values, widths)).rstrip()

        print("=== По матчам ===")
        print(line(header))
        print(line(["-" * w for w in widths]))
        for row in table:
            print(line(row))
        print()

    print("=== По аренам ===")
    print_arena_table(rows_sized)
    print("\n=== По размеру площадки ===")
    small, large = print_split(rows_sized)

    areas = [s["length"] * s["width"] for _, s in rows_sized]
    gds = [game_numbers(r)[0] - game_numbers(r)[1] for r, _ in rows_sized]
    wins = [1 if r["result"] == "победа" else 0 for r, _ in rows_sized]

    r_gd = pearson(areas, gds)
    p_gd = permutation_p(areas, gds)
    r_win = pearson(areas, wins)
    p_win = permutation_p(areas, wins, iters=5000)

    is_large = [s["length"] * s["width"] >= LARGE_AREA for _, s in rows_sized]
    p_split = exact_win_p(wins, is_large)

    print("\n=== Контроль: домашние / гостевые ===")
    for label, at_home in (("Дома", True), ("В гостях", False)):
        cells = []
        for size_label, big in (("малый", False), ("крупный", True)):
            subset = [r for r, s in rows_sized
                      if bool(r["is_home"]) == at_home
                      and (s["length"] * s["width"] >= LARGE_AREA) == big]
            w = sum(r["result"] == "победа" for r in subset)
            cells.append(f"{size_label}: {w} побед / {len(subset)}")
        print(f"{label:<10} " + "   ".join(cells))

    print("\n=== Связь размера и результата ===")
    print(f"Pearson r (площадь × разница шайб) = {r_gd:+.2f}  (r² = {r_gd ** 2:.2f}, p ≈ {p_gd:.3f})")
    print(f"Pearson r (площадь × победа)      = {r_win:+.2f}  (p ≈ {p_win:.3f})")
    s_small, s_large = summarize(small), summarize(large)
    print(
        f"Победы: {s_small['wins']}/{s_small['games']} на малом льду, "
        f"{s_large['wins']}/{s_large['games']} на крупном, точный тест p ≈ {p_split:.3f}"
    )
    if missing:
        print(f"\nНет размеров для: {', '.join(sorted(set(missing)))}")
    print("\nРазмеры арен: arena_sizes.json (с источниками). "
          f"n = {len(rows_sized)} — выборка мала, цифры описательные, не доказательство причинности.")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["arena", "length", "width", "area", "games", "home_games",
                             "wins", "draws", "losses", "win_pct", "goals_for", "goals_against",
                             "gd", "gd_per_game", "shots", "shots_against", "shots_on_goal",
                             "shots_on_goal_against", "shooting_pct", "save_pct",
                             "goals_for_pg", "goals_against_pg", "shots_pg", "shots_against_pg",
                             "sog_pg", "sog_against_pg", "goals_ratio", "shots_ratio", "sog_ratio"])
            grouped = defaultdict(list)
            for row, size in rows_sized:
                grouped[(row["arena"], size["length"], size["width"])].append(row)
            for (arena, length, width), group in sorted(grouped.items(), key=lambda kv: kv[0][1] * kv[0][2]):
                s = summarize(group)
                writer.writerow([arena, length, width, length * width, s["games"], s["home_games"],
                                 s["wins"], s["draws"], s["losses"], round(s["win_pct"]),
                                 s["gf"], s["ga"], s["gd"], round(s["gd_per_game"], 2),
                                 int(s["shots"]), int(s["shots_against"]), int(s["sog"]),
                                 int(s["sog_against"]), round(s["shooting_pct"], 1),
                                 round(s["save_pct"], 1), round(s["gf_pg"], 2),
                                 round(s["ga_pg"], 2), round(s["shots_per_game"], 1),
                                 round(s["shots_against_pg"], 1), round(s["sog_per_game"], 1),
                                 round(s["sog_against_pg"], 1), round(s["gf_ratio"], 2),
                                 round(s["shots_ratio"], 2), round(s["sog_ratio"], 2)])
        print(f"CSV: {args.csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
