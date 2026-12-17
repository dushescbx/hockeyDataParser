#!/usr/bin/env python3
"""Parse hltr.ru team match results and venues.

The site (hltr.ru) is an Angular app backed by the mtgame.ru JSON API.
A team page such as https://hltr.ru/teams/5337 loads its games from
    https://mtgame.ru/api/v1/tournament/<id>/games/?team_id=<team>
which also carries the arena ("tournament_court") and its address
("location") for every game.

Usage:
    python3 parse_hltr.py https://hltr.ru/teams/5337
    python parse_hltr.py 5337 --all-seasons
    python parse_hltr.py 5337 --tournament 4077 --include-unplayed
    python parse_hltr.py 5337 --csv matches.csv --json matches.json

Stdlib only (Python 3.9+).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://mtgame.ru/api/v1"
SITE = "https://hltr.ru"
MSK = timezone(timedelta(hours=3))
UA = "Mozilla/5.0 (compatible; hltr-parser/1.0)"

SITE_TEAM_PATH = {"hltr.ru": "/teams/{id}", "shlmos.ru": "/team/{id}"}


def site_of(value: str) -> str:
    m = re.match(r"https?://([^/]+)/", value.strip())
    return m.group(1) if m else "hltr.ru"


def get_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def get_json(url: str):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_team_id(value: str) -> int:
    m = re.search(r"/teams?/(\d+)", value) or re.fullmatch(r"\s*(\d+)\s*", value)
    if not m:
        raise SystemExit(f"Cannot find a team id in {value!r}")
    return int(m.group(1))


def discover_tournament(team_id: int, site: str = "hltr.ru") -> int | None:
    """Read the current tournament id from the team page's server-side state."""
    try:
        html = get_text(f"https://{site}{SITE_TEAM_PATH.get(site, '/teams/{id}').format(id=team_id)}")
    except Exception as exc:  # network hiccup -> fall back to --tournament
        print(f"warning: cannot read team page ({exc})", file=sys.stderr)
        return None

    if site == "shlmos.ru":
        m = re.search(r"league/(\d+)/tournament_seasons", html)
        if not m:
            return None
        try:
            teams = get_json(
                f"{API}/public_team/{team_id}/tournament_teams/?league_id={int(m.group(1))}"
            )
        except Exception:
            return None
        if isinstance(teams, list) and teams:
            return teams[0]["tournament"]["id"]
        return None

    m = re.search(r"tournament_id(?:&q;|&quot;|\")\s*:\s*(\d+)", html)
    return int(m.group(1)) if m else None


def fetch_games(team_id: int, tournament_id: int | None, league_id: int) -> list[dict]:
    if tournament_id is not None:
        base = f"{API}/tournament/{tournament_id}/games/"
    else:
        base = f"{API}/league/{league_id}/games/"

    games: dict[int, dict] = {}
    page = 1
    while True:
        query = urllib.parse.urlencode({"team_id": team_id, "page": page, "size": 200})
        batch = get_json(f"{base}?{query}")
        if not isinstance(batch, list):
            raise SystemExit(f"Unexpected API response for {base}")
        for game in batch:
            games[game["id"]] = game
        if len(batch) < 200:
            break
        page += 1
    return list(games.values())


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(MSK)


def outcome(game: dict, team_id: int) -> str:
    if game.get("status") != "closed":
        return "-"
    mine = game["team_score"] if game["team_id"] == team_id else game["competitor_team_score"]
    theirs = game["competitor_team_score"] if game["team_id"] == team_id else game["team_score"]
    if mine > theirs:
        return "победа"
    if mine < theirs:
        return "поражение"
    return "ничья"


def fetch_rounds(tournament_id: int | None) -> dict[int, str]:
    """Map round id -> round name (e.g. 1935 -> 'Регулярный чемпионат')."""
    if tournament_id is None:
        return {}
    try:
        rounds = get_json(f"{API}/tournament/{tournament_id}/rounds/")
    except Exception:
        return {}
    return {r["id"]: r.get("name", "") for r in rounds if isinstance(r, dict)}


def build_rows(games: list[dict], team_id: int, rounds: dict[int, str] | None = None) -> list[dict]:
    rounds = rounds or {}
    rows = []
    for g in games:
        dt = parse_dt(g.get("datetime"))
        court = g.get("tournament_court") or {}
        round_id = g.get("tournament_round_id")
        rows.append(
            {
                "game_id": g["id"],
                "date": dt.strftime("%Y-%m-%d") if dt else "",
                "time": dt.strftime("%H:%M") if dt else "",
                "home": g["team"]["name"],
                "away": g["competitor_team"]["name"],
                "home_score": g["team_score"],
                "away_score": g["competitor_team_score"],
                "is_home": g["team_id"] == team_id,
                "result": outcome(g, team_id),
                "status": g.get("status", ""),
                "round_id": round_id,
                "round": rounds.get(round_id, ""),
                "tour": g.get("tournament_tour"),
                "division": (g.get("tournament_group") or {}).get("name", ""),
                "arena": court.get("name", ""),
                "address": g.get("location") or court.get("address", "") or "",
                "tournament": (g.get("tournament") or {}).get("name", ""),
                "link": f"{SITE}/games/{g['id']}",
            }
        )
    rows.sort(key=lambda r: (r["date"], r["time"]))
    return rows


def plural(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return one
    if 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        return few
    return many


def print_table(rows: list[dict], team_id: int) -> None:
    if not rows:
        print("No games found.")
        return

    header = ("Дата", "Время", "Хозяева", "Счёт", "Гости", "Итог", "Арена", "Адрес")
    table = [
        (
            r["date"],
            r["time"],
            r["home"],
            f"{r['home_score']}:{r['away_score']}" if r["status"] == "closed" else "-:-",
            r["away"],
            r["result"],
            r["arena"] or "-",
            r["address"] or "-",
        )
        for r in rows
    ]
    widths = [max(len(h), *(len(str(row[i])) for row in table)) for i, h in enumerate(header)]

    def line(values):
        return "  ".join(str(v).ljust(w) for v, w in zip(values, widths)).rstrip()

    print(line(header))
    print(line(["-" * w for w in widths]))
    for row in table:
        print(line(row))

    closed = [r for r in rows if r["status"] == "closed"]
    if closed:
        wins = sum(r["result"] == "победа" for r in closed)
        draws = sum(r["result"] == "ничья" for r in closed)
        losses = sum(r["result"] == "поражение" for r in closed)
        print(
            f"\n{len(closed)} {plural(len(closed), 'матч', 'матча', 'матчей')}: "
            f"{wins} {plural(wins, 'победа', 'победы', 'побед')}, "
            f"{draws} {plural(draws, 'ничья', 'ничьи', 'ничьих')}, "
            f"{losses} {plural(losses, 'поражение', 'поражения', 'поражений')}"
        )


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(
        description="Parse hltr.ru team results and match venues."
    )
    parser.add_argument("team", help="team page URL or numeric id, e.g. https://hltr.ru/teams/5337")
    parser.add_argument("--tournament", type=int, help="tournament id (default: detected from the team page)")
    parser.add_argument("--league", type=int, default=12, help="league id for --all-seasons (default: 12)")
    parser.add_argument("--all-seasons", action="store_true", help="all games of the league, not just one tournament")
    parser.add_argument("--round", type=int, help="only games of this round id (e.g. 1935 = regular championship)")
    parser.add_argument("--all-rounds", action="store_true", help="every round of the season, not just the regular championship")
    parser.add_argument("--include-unplayed", action="store_true", help="also list scheduled/draft games")
    parser.add_argument("--csv", metavar="PATH", help="write results to a CSV file")
    parser.add_argument("--json", metavar="PATH", help="write raw parsed rows to a JSON file")
    args = parser.parse_args(argv)

    team_id = parse_team_id(args.team)
    tournament_id = None if args.all_seasons else (args.tournament or discover_tournament(team_id, site_of(args.team)))
    if not args.all_seasons and tournament_id is None:
        print("warning: tournament not detected, searching the whole league", file=sys.stderr)

    games = fetch_games(team_id, tournament_id, args.league)
    rounds = fetch_rounds(tournament_id)
    rows = build_rows(games, team_id, rounds)

    stage = ""
    stage_id = args.round
    if args.round is not None:
        rows = [r for r in rows if r["round_id"] == args.round]
        stage = rounds.get(args.round, f"round {args.round}")
    elif not args.all_rounds and rounds:
        regular = [rid for rid, name in rounds.items() if "регуляр" in name.lower()]
        if regular:
            rows = [r for r in rows if r["round_id"] in regular]
            stage_id = regular[0]
            stage = rounds[regular[0]]

    if not args.include_unplayed:
        rows = [r for r in rows if r["status"] == "closed"]

    if stage:
        print(f"Этап: {stage}" + (f" (id {stage_id})" if stage_id is not None else "") + "\n")
    print_table(rows, team_id)

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["game_id"])
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nCSV: {args.csv}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=2)
        print(f"JSON: {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
