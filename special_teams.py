#!/usr/bin/env python3
"""Power-play (реализация большинства) and penalty-kill (реализация меньшинства).

Data comes from the mtgame.ru JSON API:

  * match list       /api/v1/tournament/<id>/games/?team_id=<team>
  * event logs       /api/v1/tournament_hockey_game/<game_id>/logs/
  * game rosters     /api/v1/tournament_game/<game_id>/users/
                     (maps game_user_id -> team_id)
  * per-game totals  /api/v1/hockey_statistic/?group_by=team&game_id=<game_id>
                     (penalty minutes)

A power-play opportunity is a non-coincidental minor/major/match penalty by the
opponent (for PP) or by the team itself (for PK).  Goals and shots are taken
from log events tagged advantage=power_play / shorthanded, so they match the
site's team statistics.

Usage:
    python special_teams.py 5337
    python special_teams.py https://hltr.ru/teams/5337 --csv special_teams.csv
    python special_teams.py 5337 --all-rounds
 python3 special_teams.py 5337 --penalties
 python3 special_teams.py https://shlmos.ru/team/5320 --penalties
 python3 special_teams.py 5337 --periods

"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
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

# Penalties that put the offending team a skater down.
PP_PENALTY_TYPES = {"minor_penalty", "major_penalty", "match_penalty"}
# Penalty types counted by --penalties.
PENALTY_TYPE_ORDER = ("minor_penalty", "major_penalty")
PENALTY_STAT_TYPES = set(PENALTY_TYPE_ORDER)
PENALTY_MINUTES = {"minor_penalty": 2, "major_penalty": 5}
SHOT_TYPES = {"goal", "shot_on_goal", "shot_miss", "shot_blocked"}
SOG_TYPES = {"goal", "shot_on_goal"}

STAT_KEYS = (
    "games",
    "pp_goals",
    "pp_opps",
    "pp_shots",
    "pp_sog",
    "pk_goals_against",
    "pk_opps",
    "pk_shots_against",
    "pk_sog_against",
    "sh_goals_for",
    "sh_goals_against",
    "pim_for",
    "pim_against",
    "has_pim",
)


def fetch_logs(game_id: int) -> list[dict] | None:
    try:
        data = get_json(f"{API}/tournament_hockey_game/{game_id}/logs/")
    except Exception:
        return None
    if not isinstance(data, list):
        return None
    return [row for row in data if isinstance(row, dict)]


_USERS_CACHE: dict[int, list[dict]] = {}


def fetch_users(game_id: int) -> list[dict]:
    if game_id not in _USERS_CACHE:
        try:
            users = get_json(f"{API}/tournament_game/{game_id}/users/")
        except Exception:
            users = []
        _USERS_CACHE[game_id] = [u for u in users if isinstance(u, dict)] if isinstance(users, list) else []
    return _USERS_CACHE[game_id]


def fetch_team_map(game_id: int) -> dict[int, int]:
    """game_user_id -> team_id."""
    return {
        u["id"]: (u.get("team_user") or {}).get("team_id")
        for u in fetch_users(game_id)
        if u.get("id") is not None
    }


def fetch_player_info(game_id: int) -> dict[int, tuple[int, str]]:
    """game_user_id -> (global user id, player full name)."""
    info = {}
    for u in fetch_users(game_id):
        if u.get("id") is None:
            continue
        user = (u.get("team_user") or {}).get("user") or {}
        parts = [user.get("last_name"), user.get("first_name")]
        name = " ".join(p for p in parts if p) or f"#{u['id']}"
        info[u["id"]] = (user.get("id") or u["id"], name)
    return info


def fetch_game_stats(game_id: int) -> dict[int, dict]:
    try:
        rows = get_json(f"{API}/hockey_statistic/?group_by=team&game_id={game_id}")
    except Exception:
        return {}
    return {r["team_id"]: r for r in rows if isinstance(r, dict)}


def load_sizes() -> dict:
    try:
        with open(SIZES_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def size_of(arena: str, sizes: dict) -> dict | None:
    if arena in sizes:
        return sizes[arena]
    arena_l = arena.lower()
    for key, value in sizes.items():
        key_l = key.lower()
        if arena_l.startswith(key_l) or key_l.startswith(arena_l):
            return value
    return None


def parse_game(logs: list[dict], team_map: dict[int, int], team_id: int) -> dict:
    """Count PP/PK events for one team from a game's event log."""
    out = {
        "pp_goals": 0,
        "pp_opps": 0,
        "pp_shots": 0,
        "pp_sog": 0,
        "pk_goals_against": 0,
        "pk_opps": 0,
        "pk_shots_against": 0,
        "pk_sog_against": 0,
        "sh_goals_for": 0,
        "sh_goals_against": 0,
    }

    for entry in logs:
        log_type = entry.get("log_type")
        actor_id = entry.get("game_user_id")
        actor_team = team_map.get(actor_id)
        if log_type in PP_PENALTY_TYPES:
            offender_id = entry.get("penalized_game_user_id") or actor_id
            offender_team = team_map.get(offender_id, actor_team)
            if entry.get("mutual_penalty") or offender_team is None:
                continue
            if offender_team == team_id:
                out["pk_opps"] += 1
            else:
                out["pp_opps"] += 1
            continue

        if actor_team is None:
            continue
        advantage = entry.get("advantage")

        if log_type in SHOT_TYPES and advantage == "power_play":
            is_sog = log_type in SOG_TYPES
            is_goal = log_type == "goal"
            if actor_team == team_id:
                out["pp_shots"] += 1
                if is_sog:
                    out["pp_sog"] += 1
                if is_goal:
                    out["pp_goals"] += 1
            else:
                out["pk_shots_against"] += 1
                if is_sog:
                    out["pk_sog_against"] += 1
                if is_goal:
                    out["pk_goals_against"] += 1

        if log_type == "goal" and advantage == "shorthanded":
            if actor_team == team_id:
                out["sh_goals_for"] += 1
            else:
                out["sh_goals_against"] += 1

    return out


def parse_penalties(logs: list[dict], team_map: dict[int, int], team_id: int) -> tuple[dict, dict]:
    """Count team minor/major penalties by type and by penalized player."""
    totals = {log_type: 0 for log_type in PENALTY_TYPE_ORDER}
    players: dict[int, dict] = {}
    for entry in logs:
        log_type = entry.get("log_type")
        if log_type not in PENALTY_STAT_TYPES:
            continue
        actor_id = entry.get("game_user_id")
        offender_id = entry.get("penalized_game_user_id") or actor_id
        offender_team = team_map.get(offender_id, team_map.get(actor_id))
        if offender_team != team_id:
            continue
        totals[log_type] += 1
        if offender_id is not None:
            bucket = players.setdefault(offender_id, {t: 0 for t in PENALTY_TYPE_ORDER})
            bucket[log_type] += 1
    return totals, players


PERIOD_STAT_KEYS = ("goals_for", "goals_against")


def new_period_bucket() -> dict:
    return {key: 0 for key in PERIOD_STAT_KEYS}


def parse_periods(logs: list[dict], team_map: dict[int, int], team_id: int) -> dict[int, dict]:
    """Count goals for and against by period for one team."""
    periods: dict[int, dict] = defaultdict(new_period_bucket)
    for entry in logs:
        if entry.get("log_type") != "goal":
            continue
        period = entry.get("period")
        if period is None:
            continue
        actor_team = team_map.get(entry.get("game_user_id"))
        if actor_team is None:
            continue
        bucket = periods[int(period)]
        if actor_team == team_id:
            bucket["goals_for"] += 1
        else:
            bucket["goals_against"] += 1
    return dict(periods)


def print_periods(rows: list[dict]) -> None:
    totals: dict[int, dict] = {}
    for row in rows:
        for period, parsed in row.get("_periods", {}).items():
            bucket = totals.setdefault(period, new_period_bucket())
            for key in PERIOD_STAT_KEYS:
                bucket[key] += parsed.get(key, 0)

    def period_name(period: int) -> str:
        return str(period) if period <= 3 else ("ОТ" if period == 4 else f"{period}")

    table = []
    overall = new_period_bucket()
    for period in sorted(totals):
        b = totals[period]
        for key in PERIOD_STAT_KEYS:
            overall[key] += b.get(key, 0)
        table.append((period_name(period), b["goals_for"], b["goals_against"]))
    table.append(("Итого", overall["goals_for"], overall["goals_against"]))
    print("\n=== Голы по периодам ===")
    print_table(("Период", "Голы", "Пропущенные"), table)


def empty_summary() -> dict:
    return {key: 0 for key in STAT_KEYS}


def add_game(summary: dict, game: dict) -> None:
    summary["games"] += 1
    for key in (
        "pp_goals",
        "pp_opps",
        "pp_shots",
        "pp_sog",
        "pk_goals_against",
        "pk_opps",
        "pk_shots_against",
        "pk_sog_against",
        "sh_goals_for",
        "sh_goals_against",
    ):
        summary[key] += game.get(key, 0)
    if game.get("has_pim"):
        summary["pim_for"] += game.get("pim_for", 0)
        summary["pim_against"] += game.get("pim_against", 0)
        summary["has_pim"] = 1


def pct(numerator: int, denominator: int):
    return 100 * numerator / denominator if denominator else None


def fmt_pct(value) -> str:
    return "—" if value is None else f"{value:.1f}%"


def print_table(header: tuple, table: list[tuple]) -> None:
    if not table:
        print("(нет данных)")
        return
    widths = [max(len(str(h)), *(len(str(r[i])) for r in table)) for i, h in enumerate(header)]

    def line(values):
        return "  ".join(str(v).ljust(w) for v, w in zip(values, widths)).rstrip()

    print(line(header))
    print(line(["-" * w for w in widths]))
    for row in table:
        print(line(row))


def summarize_rows(rows: list[dict]) -> dict:
    summary = empty_summary()
    for row in rows:
        add_game(summary, row)
    return summary


def print_overall(summary: dict) -> None:
    pp_pct = pct(summary["pp_goals"], summary["pp_opps"])
    pp_shot_pct = pct(summary["pp_goals"], summary["pp_shots"])
    pk_pct = pct(summary["pk_opps"] - summary["pk_goals_against"], summary["pk_opps"])
    pk_save_pct = pct(
        summary["pk_sog_against"] - summary["pk_goals_against"],
        summary["pk_sog_against"],
    )
    games = summary["games"]

    print("=== Большинство (PP) ===")
    print_table(
        ("И", "Голы", "Попытки", "Реализ.", "Броски", "В створ", "Реализ. бросков", "Голов/игра"),
        [(
            games,
            summary["pp_goals"],
            summary["pp_opps"],
            fmt_pct(pp_pct),
            summary["pp_shots"],
            summary["pp_sog"],
            fmt_pct(pp_shot_pct),
            f"{summary['pp_goals'] / games:.2f}" if games else "—",
        )],
    )

    print("\n=== Меньшинство (PK) ===")
    print_table(
        ("И", "Пропущено", "Попытки", "Реализ.", "Броски соп.", "В створ", "Сейвы%", "Голы в меньш.", "PIM"),
        [(
            games,
            summary["pk_goals_against"],
            summary["pk_opps"],
            fmt_pct(pk_pct),
            summary["pk_shots_against"],
            summary["pk_sog_against"],
            fmt_pct(pk_save_pct),
            summary["sh_goals_for"],
            summary["pim_for"] if summary["has_pim"] else "—",
        )],
    )
    print(
        "Реализ. большинства = голы в большинстве / попытки большинства; "
        "реализ. меньшинства = (попытки соперника − его голы) / попытки соперника."
    )
    print(
        "«Реализ. бросков» = голы в большинстве / броски в большинстве (pp_goals_percent в API); "
        "«Голы в меньш.» = наши голы в меньшинстве (SHG)."
    )


def print_by_arena(rows: list[dict], sizes: dict) -> None:
    groups = defaultdict(list)
    for row in rows:
        size = size_of(row["arena"], sizes) or {}
        groups[(row["arena"], size.get("length"), size.get("width"))].append(row)

    header = ("Арена", "Размер", "И", "PP гол/поп", "PP%", "PP броски",
              "PK гол/поп", "PK%", "Сейвы PK%", "SHG")
    table = []
    for (arena, length, width), group in sorted(
        groups.items(),
        key=lambda kv: ((kv[0][1] or 0) * (kv[0][2] or 0), kv[0][0]),
    ):
        s = summarize_rows(group)
        pp_pct = pct(s["pp_goals"], s["pp_opps"])
        pk_pct = pct(s["pk_opps"] - s["pk_goals_against"], s["pk_opps"])
        pk_save = pct(s["pk_sog_against"] - s["pk_goals_against"], s["pk_sog_against"])
        size_label = f"{length}×{width}" if length and width else "—"
        table.append((
            arena or "—",
            size_label,
            s["games"],
            f"{s['pp_goals']}/{s['pp_opps']}",
            fmt_pct(pp_pct),
            s["pp_shots"],
            f"{s['pk_goals_against']}/{s['pk_opps']}",
            fmt_pct(pk_pct),
            fmt_pct(pk_save),
            s["sh_goals_for"],
        ))
    print("\n=== По аренам ===")
    print_table(header, table)


def print_arena_records(rows: list[dict], sizes: dict) -> None:
    """Win/draw/loss record by arena and rink dimensions."""
    groups = defaultdict(list)
    for row in rows:
        size = size_of(row["arena"], sizes) or {}
        groups[(row["arena"], size.get("length"), size.get("width"))].append(row)

    header = ("Арена", "Размер", "И", "В", "Н", "П", "В%", "О")
    table = []
    for (arena, length, width), group in sorted(
        groups.items(),
        key=lambda kv: ((kv[0][1] or 0) * (kv[0][2] or 0), kv[0][0]),
    ):
        wins = sum(1 for r in group if r.get("result") == "победа")
        draws = sum(1 for r in group if r.get("result") == "ничья")
        losses = sum(1 for r in group if r.get("result") == "поражение")
        games = len(group)
        points = 2 * wins + draws
        size_label = f"{length}×{width}" if length and width else "—"
        table.append((
            arena or "—",
            size_label,
            games,
            wins,
            draws,
            losses,
            fmt_pct(pct(wins, games)),
            points,
        ))
    print("\n=== Результаты по аренам ===")
    print_table(header, table)


def print_penalties(rows: list[dict]) -> None:
    games = len(rows)
    totals = {log_type: 0 for log_type in PENALTY_TYPE_ORDER}
    players: dict[int, dict] = {}
    for row in rows:
        for log_type, count in row.get("_penalty_totals", {}).items():
            totals[log_type] += count
        for key, info in row.get("_penalty_players", {}).items():
            bucket = players.setdefault(
                key,
                {"name": info["name"], "counts": {t: 0 for t in PENALTY_TYPE_ORDER}},
            )
            bucket["name"] = info["name"]
            for log_type, count in info["counts"].items():
                bucket["counts"][log_type] += count

    def per_game(value: int) -> str:
        return f"{value / games:.2f}" if games else "—"

    def minutes(counts: dict) -> int:
        return sum(counts.get(t, 0) * PENALTY_MINUTES[t] for t in PENALTY_TYPE_ORDER)

    total_all = sum(totals.values())
    total_minutes = minutes(totals)
    print("\n=== Штрафы команды (minor_penalty, major_penalty) ===")
    print_table(
        ("Тип", "Всего", "За матч", "Минуты", "Мин/матч"),
        [
            (
                log_type,
                totals[log_type],
                per_game(totals[log_type]),
                totals[log_type] * PENALTY_MINUTES[log_type],
                per_game(totals[log_type] * PENALTY_MINUTES[log_type]),
            )
            for log_type in PENALTY_TYPE_ORDER
        ]
        + [("Итого", total_all, per_game(total_all), total_minutes, per_game(total_minutes))],
    )

    player_table = []
    for bucket in sorted(
        players.values(),
        key=lambda b: (-minutes(b["counts"]), -sum(b["counts"].values()), b["name"]),
    ):
        total = sum(bucket["counts"].values())
        total_min = minutes(bucket["counts"])
        player_table.append((
            bucket["name"],
            *(bucket["counts"][log_type] for log_type in PENALTY_TYPE_ORDER),
            total,
            per_game(total),
            total_min,
            per_game(total_min),
        ))
    print("\n=== Штрафы по игрокам ===")
    print_table(
        ("Игрок", *PENALTY_TYPE_ORDER, "Всего", "За матч", "Минуты", "Мин/матч"),
        player_table,
    )


def print_per_game(rows: list[dict]) -> None:
    header = ("Дата", "Арена", "Соперник", "Счёт", "PP гол/поп", "PP%",
              "PP броски", "PK гол/поп", "PK%", "SHG", "PIM")
    table = []
    for row in sorted(rows, key=lambda r: (r["date"], r["time"])):
        opponent = row["away"] if row["is_home"] else row["home"]
        gf, ga = (row["home_score"], row["away_score"]) if row["is_home"] else (
            row["away_score"], row["home_score"])
        pp_pct = pct(row["pp_goals"], row["pp_opps"])
        pk_pct = pct(row["pk_opps"] - row["pk_goals_against"], row["pk_opps"])
        table.append((
            row["date"],
            row["arena"] or "—",
            opponent,
            f"{gf}:{ga}",
            f"{row['pp_goals']}/{row['pp_opps']}",
            fmt_pct(pp_pct),
            row["pp_shots"],
            f"{row['pk_goals_against']}/{row['pk_opps']}",
            fmt_pct(pk_pct),
            row["sh_goals_for"],
            row["pim_for"] if row["has_pim"] else "—",
        ))
    print("\n=== По матчам ===")
    print_table(header, table)


def collect_team_rows(
    team_id: int,
    tournament_id: int | None,
    league: int = 12,
    round_id: int | None = None,
    all_rounds: bool = False,
    with_periods: bool = False,
    with_penalties: bool = False,
) -> list[dict]:
    """Load closed matches of a team and enrich them with parsed log stats."""
    rounds = fetch_rounds(tournament_id)
    rows = build_rows(fetch_games(team_id, tournament_id, league), team_id, rounds)
    if round_id is not None:
        rows = [r for r in rows if r["round_id"] == round_id]
    elif not all_rounds:
        regular = [rid for rid, name in rounds.items() if "регуляр" in name.lower()]
        if regular:
            rows = [r for r in rows if r["round_id"] in regular]
    rows = [r for r in rows if r["status"] == "closed"]

    enriched = []
    for row in rows:
        logs = fetch_logs(row["game_id"])
        if logs is None:
            print(f"warning: no event logs for game {row['game_id']}, skipped", file=sys.stderr)
            continue
        team_map = fetch_team_map(row["game_id"])
        stats = fetch_game_stats(row["game_id"])
        own_stats = stats.get(team_id) or {}
        opp_id = next((tid for tid in stats if tid != team_id), None)
        opp_stats = stats.get(opp_id) or {}

        game = parse_game(logs, team_map, team_id)
        if with_penalties:
            penalty_totals, penalty_players = parse_penalties(logs, team_map, team_id)
            player_info = fetch_player_info(row["game_id"])
            named_players = {}
            for pid, counts in penalty_players.items():
                key, name = player_info.get(pid, (pid, f"#{pid}"))
                named_players[key] = {"name": name, "counts": counts}
        if own_stats or opp_stats:
            game["has_pim"] = True
            game["pim_for"] = int(own_stats.get("penalty_minutes") or 0)
            game["pim_against"] = int(opp_stats.get("penalty_minutes") or 0)
        else:
            game["has_pim"] = False
            game["pim_for"] = 0
            game["pim_against"] = 0

        row = dict(row)
        row.update(game)
        if with_penalties:
            row["_penalty_totals"] = penalty_totals
            row["_penalty_players"] = named_players
        if with_periods:
            row["_periods"] = parse_periods(logs, team_map, team_id)
        enriched.append(row)
    return enriched


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="Power-play and penalty-kill statistics from mtgame.ru event logs."
    )
    parser.add_argument("team", help="team page URL or numeric id")
    parser.add_argument("--tournament", type=int, help="tournament id (default: detected)")
    parser.add_argument("--league", type=int, default=12)
    parser.add_argument("--round", type=int, help="only this round id")
    parser.add_argument("--all-rounds", action="store_true", help="include other stages")
    parser.add_argument("--csv", metavar="PATH", help="write the per-game table to CSV")
    parser.add_argument(
        "--penalties",
        action="store_true",
        help="show team minor/major penalties, totals and per match",
    )
    parser.add_argument(
        "--periods",
        action="store_true",
        help="show goals for and against by period",
    )
    args = parser.parse_args(argv)

    team_id = parse_team_id(args.team)
    tournament_id = args.tournament or discover_tournament(team_id, site_of(args.team))

    enriched = collect_team_rows(
        team_id,
        tournament_id,
        league=args.league,
        round_id=args.round,
        all_rounds=args.all_rounds,
        with_periods=args.periods,
        with_penalties=args.penalties,
    )
    if not enriched:
        print("No closed matches with event logs found.")
        return 1

    summary = summarize_rows(enriched)
    print(f"Матчей: {summary['games']}\n")
    print_overall(summary)
    if args.penalties:
        print_penalties(enriched)
    if args.periods:
        print_periods(enriched)
    print_per_game(enriched)
    print_by_arena(enriched, load_sizes())

    if args.csv:
        fieldnames = [
            "game_id", "date", "time", "arena", "opponent", "is_home",
            "score_for", "score_against", "result",
            "pp_goals", "pp_opps", "pp_pct", "pp_shots", "pp_sog", "pp_shot_pct",
            "pk_goals_against", "pk_opps", "pk_pct", "pk_shots_against",
            "pk_sog_against", "pk_save_pct", "sh_goals_for", "sh_goals_against",
            "pim_for", "pim_against",
        ]
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for row in sorted(enriched, key=lambda r: (r["date"], r["time"])):
                opponent = row["away"] if row["is_home"] else row["home"]
                gf, ga = (row["home_score"], row["away_score"]) if row["is_home"] else (
                    row["away_score"], row["home_score"])
                pp_pct = pct(row["pp_goals"], row["pp_opps"])
                pp_shot_pct = pct(row["pp_goals"], row["pp_shots"])
                pk_pct = pct(row["pk_opps"] - row["pk_goals_against"], row["pk_opps"])
                pk_save_pct = pct(
                    row["pk_sog_against"] - row["pk_goals_against"],
                    row["pk_sog_against"],
                )
                writer.writerow({
                    "game_id": row["game_id"],
                    "date": row["date"],
                    "time": row["time"],
                    "arena": row["arena"],
                    "opponent": opponent,
                    "is_home": row["is_home"],
                    "score_for": gf,
                    "score_against": ga,
                    "result": row["result"],
                    "pp_goals": row["pp_goals"],
                    "pp_opps": row["pp_opps"],
                    "pp_pct": round(pp_pct, 1) if pp_pct is not None else "",
                    "pp_shots": row["pp_shots"],
                    "pp_sog": row["pp_sog"],
                    "pp_shot_pct": round(pp_shot_pct, 1) if pp_shot_pct is not None else "",
                    "pk_goals_against": row["pk_goals_against"],
                    "pk_opps": row["pk_opps"],
                    "pk_pct": round(pk_pct, 1) if pk_pct is not None else "",
                    "pk_shots_against": row["pk_shots_against"],
                    "pk_sog_against": row["pk_sog_against"],
                    "pk_save_pct": round(pk_save_pct, 1) if pk_save_pct is not None else "",
                    "sh_goals_for": row["sh_goals_for"],
                    "sh_goals_against": row["sh_goals_against"],
                    "pim_for": row["pim_for"] if row["has_pim"] else "",
                    "pim_against": row["pim_against"] if row["has_pim"] else "",
                })
        print(f"\nCSV: {args.csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
