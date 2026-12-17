#!/usr/bin/env python3
"""Compact team report: by arenas, PP/PK, and goals by period.

Usage:
    python team_report.py https://shlmos.ru/team/5320
    python team_report.py 5337
    python team_report.py https://hltr.ru/teams/5337 --all-rounds
"""

from __future__ import annotations

import argparse
import sys

from parse_hltr import discover_tournament, parse_team_id, site_of
from special_teams import (
    collect_team_rows,
    load_sizes,
    print_arena_records,
    print_by_arena,
    print_overall,
    print_periods,
    summarize_rows,
)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="Team report: by arenas, PP/PK, and goals by period."
    )
    parser.add_argument("team", help="team page URL or numeric id")
    parser.add_argument("--tournament", type=int, help="tournament id (default: detected)")
    parser.add_argument("--league", type=int, default=12)
    parser.add_argument("--round", type=int, help="only this round id")
    parser.add_argument("--all-rounds", action="store_true", help="include other stages")
    args = parser.parse_args(argv)

    team_id = parse_team_id(args.team)
    tournament_id = args.tournament or discover_tournament(team_id, site_of(args.team))

    rows = collect_team_rows(
        team_id,
        tournament_id,
        league=args.league,
        round_id=args.round,
        all_rounds=args.all_rounds,
        with_periods=True,
    )
    if not rows:
        print("No closed matches with event logs found.")
        return 1

    summary = summarize_rows(rows)
    sizes = load_sizes()
    print(f"Матчей: {summary['games']}\n")
    print_by_arena(rows, sizes)
    print_arena_records(rows, sizes)
    print_overall(summary)
    print_periods(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
