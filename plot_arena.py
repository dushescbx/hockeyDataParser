#!/usr/bin/env python3
"""Plot rink size vs results (wins/losses) for the regular championship.

Builds a dependency-free SVG chart (no matplotlib needed):

  left panel  – every match: rink area vs goal difference, coloured W/D/L,
                with the least-squares line and Pearson r;
  right panel – win share per arena, sorted by rink area.

Outputs arena_chart.svg + arena_chart.html (open in a browser).

Usage:
    python plot_arena.py 5337
    python plot_arena.py https://hltr.ru/teams/5337 --all-rounds
"""

import argparse
import html
import sys
from pathlib import Path

from analyze_arena import LARGE_AREA, exact_win_p, game_numbers, load_sizes, pearson, size_of, summarize
from parse_hltr import build_rows, discover_tournament, fetch_games, fetch_rounds, parse_team_id, site_of

W, H = 1000, 560
COL = {"победа": "#2f9e5f", "ничья": "#8a8f98", "поражение": "#d0463b"}
LABEL = {"победа": "победа", "ничья": "ничья", "поражение": "поражение"}


def select_rows(team_id: int, tournament_id: int | None, league: int,
                round_id: int | None, all_rounds: bool) -> list[dict]:
    rounds = fetch_rounds(tournament_id)
    rows = build_rows(fetch_games(team_id, tournament_id, league), team_id, rounds)
    if round_id is not None:
        rows = [r for r in rows if r["round_id"] == round_id]
    elif not all_rounds:
        regular = [rid for rid, name in rounds.items() if "регуляр" in name.lower()]
        if regular:
            rows = [r for r in rows if r["round_id"] in regular]
    return [r for r in rows if r["status"] == "closed"]


def area_of(row: dict, sizes: dict) -> int | None:
    size = size_of(row["arena"], sizes)
    return size["length"] * size["width"] if size else None


def short_arena(name: str) -> str:
    for prefix in ("ЛД Arena Play ", "Ice Athletics ", "Лед на ", "ЛД ", "ЛК ", "ЛДС "):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name


def scatter_panel(games: list[tuple[dict, int]], x0: float, y0: float, w: float, h: float) -> list[str]:
    areas = [a for _, a in games]
    diffs = [game_numbers(r)[0] - game_numbers(r)[1] for r, _ in games]
    r = pearson(areas, diffs)

    xmin, xmax = 1400, 1850
    ymin, ymax = -4, 12
    sx = lambda a: x0 + (a - xmin) / (xmax - xmin) * w
    sy = lambda d: y0 + h - (d - ymin) / (ymax - ymin) * h

    out = [f'<rect x="{x0}" y="{y0}" width="{w}" height="{h}" fill="#fff"/>']
    for v in range(ymin, ymax + 1, 4):
        y = sy(v)
        out.append(f'<line x1="{x0}" y1="{y:.1f}" x2="{x0 + w}" y2="{y:.1f}" stroke="#e8e8ee"/>')
        out.append(f'<text x="{x0 - 10}" y="{y + 4:.1f}" text-anchor="end" font-size="11" fill="#666">{v:+d}</text>')
    for a in sorted(set(areas)):
        x = sx(a)
        out.append(f'<line x1="{x:.1f}" y1="{y0}" x2="{x:.1f}" y2="{y0 + h}" stroke="#e8e8ee"/>')
        out.append(f'<text x="{x:.1f}" y="{y0 + h + 20}" text-anchor="middle" font-size="11" fill="#666">{a}</text>')

    out.append(f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y0 + h}" stroke="#999"/>')
    out.append(f'<line x1="{x0}" y1="{sy(0):.1f}" x2="{x0 + w}" y2="{sy(0):.1f}" stroke="#bbb"/>')
    out.append(f'<text x="{x0 + w / 2:.0f}" y="{y0 + h + 40}" text-anchor="middle" font-size="12" fill="#444">'
               f'площадь катка, м² · по вертикали — разница шайб</text>')

    # least-squares line
    n = len(areas)
    ma, md = sum(areas) / n, sum(diffs) / n
    var = sum((a - ma) ** 2 for a in areas)
    slope = sum((a - ma) * (d - md) for a, d in zip(areas, diffs)) / var if var else 0
    icpt = md - slope * ma
    out.append(f'<line x1="{sx(xmin):.1f}" y1="{sy(slope * xmin + icpt):.1f}" '
               f'x2="{sx(xmax):.1f}" y2="{sy(slope * xmax + icpt):.1f}" '
               f'stroke="#3b6fb5" stroke-width="2" stroke-dasharray="6 4" opacity="0.8"/>')

    # points, jittered within their arena cluster
    seen: dict[int, int] = {}
    for (row, area), diff in zip(games, diffs):
        idx = seen.get(area, 0)
        seen[area] = idx + 1
        offset = (idx - 1.5) * 7
        x, y = sx(area) + offset, sy(diff)
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6.5" fill="{COL[row["result"]]}" '
                   f'stroke="#fff" stroke-width="2"/>')

    # cluster names only when there are few arenas
    names: dict[int, set[str]] = {}
    for row, area in games:
        names.setdefault(area, set()).add(short_arena(row["arena"]))
    if len(names) <= 4:
        for area, arena_names in names.items():
            label = " / ".join(sorted(arena_names))
            if len(label) > 34:
                continue
            top = min(sy(game_numbers(r)[0] - game_numbers(r)[1]) for r, a in games if a == area)
            cx = min(max(sx(area), x0 + 60), x0 + w - 60)
            out.append(f'<text x="{cx:.1f}" y="{top - 16:.1f}" text-anchor="middle" '
                       f'font-size="9" fill="#555">{html.escape(label)}</text>')

    out.append(f'<text x="{x0 + 12}" y="{y0 + 18}" font-size="12" fill="#3b6fb5">'
               f'r = {r:+.2f} · r² = {r * r:.2f} · n = {n}</text>')
    return out


def bars_panel(games: list[tuple[dict, int]], x0: float, y0: float, w: float, h: float) -> list[str]:
    groups: dict[tuple[str, int], list[dict]] = {}
    for row, area in games:
        groups.setdefault((row["arena"], area), []).append(row)
    ordered = sorted(groups.items(), key=lambda kv: kv[0][1])

    out = [f'<rect x="{x0}" y="{y0}" width="{w}" height="{h}" fill="#fff"/>']
    left = x0 + 165
    width_px = w - 165 - 80
    row_h = h / max(len(ordered), 1)

    for i, ((arena, area), rows) in enumerate(ordered):
        s = summarize(rows)
        cy = y0 + row_h * i + row_h / 2
        y = cy - 16
        bar = s["win_pct"] / 100 * width_px
        color = COL["победа"] if s["win_pct"] >= 50 else COL["поражение"]
        out.append(f'<text x="{left - 10}" y="{cy + 4:.1f}" text-anchor="end" font-size="11" fill="#333">'
                   f'{html.escape(short_arena(arena))}</text>')
        out.append(f'<rect x="{left}" y="{y:.1f}" width="{width_px}" height="26" fill="#f1f1f5" rx="4"/>')
        out.append(f'<rect x="{left}" y="{y:.1f}" width="{bar:.1f}" height="26" fill="{color}" rx="4"/>')
        out.append(f'<text x="{left}" y="{cy + 28:.1f}" font-size="10" fill="#555">'
                   f'{s["win_pct"]:.0f}% · {s["wins"]}–{s["draws"]}–{s["losses"]} · {area} м²</text>')

    out.append(f'<line x1="{left}" y1="{y0}" x2="{left}" y2="{y0 + h}" stroke="#ccc"/>')
    for pct in (0, 25, 50, 75, 100):
        x = left + pct / 100 * width_px
        out.append(f'<line x1="{x:.1f}" y1="{y0}" x2="{x:.1f}" y2="{y0 + h}" stroke="#eee"/>')
        out.append(f'<text x="{x:.1f}" y="{y0 + h + 16}" text-anchor="middle" font-size="10" fill="#777">{pct}%</text>')
    out.append(f'<text x="{left + width_px / 2:.0f}" y="{y0 + h + 34}" text-anchor="middle" '
               f'font-size="12" fill="#444">доля побед</text>')

    small = [r for r, a in games if a < LARGE_AREA]
    large = [r for r, a in games if a >= LARGE_AREA]
    wins = [1 if r["result"] == "победа" else 0 for r, _ in games]
    is_large = [a >= LARGE_AREA for _, a in games]
    p = exact_win_p(wins, is_large)
    out.append(f'<text x="{x0}" y="{y0 + h + 58}" font-size="11" fill="#444">'
               f'малый лёд {summarize(small)["wins"]}/{len(small)} · крупный {summarize(large)["wins"]}/{len(large)} '
               f'· точный p = {p:.3f}</text>')
    return out


def build_svg(games: list[tuple[dict, int]], team_name: str) -> str:
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'font-family="Inter, Arial, sans-serif">',
        f'<rect width="{W}" height="{H}" fill="#fafafc"/>',
        f'<text x="40" y="38" font-size="19" font-weight="700" fill="#1a1a1a">'
        f'{html.escape(team_name)} · регулярный чемпионат</text>',
        '<text x="40" y="60" font-size="13" fill="#666">размер площадки и результат матчей</text>',
    ]

    x, y = 40, 120
    gap = 40
    panel_w = (W - 80 - gap) / 2
    panel_h = 330

    parts.append(f'<text x="{x}" y="{y - 12}" font-size="13" font-weight="600" fill="#222">'
                 'каждый матч: площадь катка и разница шайб</text>')
    parts += scatter_panel(games, x, y, panel_w, panel_h)

    x2 = x + panel_w + gap
    parts.append(f'<text x="{x2}" y="{y - 12}" font-size="13" font-weight="600" fill="#222">'
                 'результат по аренам</text>')
    parts += bars_panel(games, x2, y, panel_w, panel_h)

    # legend
    lx, ly = 40, H - 40
    for i, key in enumerate(("победа", "ничья", "поражение")):
        parts.append(f'<circle cx="{lx + i * 110}" cy="{ly}" r="6" fill="{COL[key]}"/>')
        parts.append(f'<text x="{lx + i * 110 + 12}" y="{ly + 4}" font-size="12" fill="#444">{LABEL[key]}</text>')

    parts.append(f'<text x="{W - 40}" y="{H - 14}" text-anchor="end" font-size="10" fill="#888">'
                 'источник: mtgame.ru API · размеры: arena_sizes.json</text>')
    parts.append("</svg>")
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="Plot rink size vs results.")
    parser.add_argument("team", help="team page URL or numeric id")
    parser.add_argument("--tournament", type=int, help="tournament id (default: detected)")
    parser.add_argument("--league", type=int, default=12)
    parser.add_argument("--round", type=int, help="only this round id")
    parser.add_argument("--all-rounds", action="store_true", help="include other stages")
    parser.add_argument("--svg", default="arena_chart.svg", help="output SVG path")
    parser.add_argument("--html", default="arena_chart.html", help="output HTML path")
    args = parser.parse_args(argv)

    team_id = parse_team_id(args.team)
    tournament_id = args.tournament or discover_tournament(team_id, site_of(args.team))
    rows = select_rows(team_id, tournament_id, args.league, args.round, args.all_rounds)

    sizes = load_sizes()
    games = [(r, a) for r in rows if (a := area_of(r, sizes)) is not None]
    if not games:
        print("No matches with known arena sizes.")
        return 1

    team_name = rows[0]["home"] if rows[0]["is_home"] else rows[0]["away"]
    svg = build_svg(games, team_name)
    Path(args.svg).write_text(svg, encoding="utf-8")

    Path(args.html).write_text(
        "<!doctype html><meta charset='utf-8'><title>" + html.escape(team_name) + " — арены</title>"
        "<style>body{margin:0;background:#f2f2f6;display:flex;justify-content:center;padding:24px}"
        "svg{max-width:100%;height:auto;box-shadow:0 2px 16px #0002;border-radius:8px}</style>"
        + svg,
        encoding="utf-8",
    )

    print(f"Matches: {len(games)}")
    print(f"SVG:  {Path(args.svg).resolve()}")
    print(f"HTML: {Path(args.html).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
