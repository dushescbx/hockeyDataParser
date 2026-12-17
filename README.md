# hltr.ru / shlmos.ru team parser

Parses match results and venues for a team on
[hltr.ru](https://hltr.ru) (Хоккейная Лига «Трудовые Резервы») and
[shlmos.ru](https://shlmos.ru) (SHL). Team pages:
`https://hltr.ru/teams/<id>` and `https://shlmos.ru/team/<id>` — pass the URL
and the season/tournament is detected automatically.

Generated outputs (`matches_*.csv|json`, `arena_stats*.csv`,
`player_arena*.csv`, `arena_chart*.svg|html`) are gitignored — recreate them by
running the scripts. `arena_sizes.json` is hand-maintained source data and is
kept in the repo.

The site is an Angular app; its data comes from the public JSON API of the
platform, so no HTML scraping is needed:

- `GET https://mtgame.ru/api/v1/tournament/<id>/games/?team_id=<team>&page=1&size=200`
  — all games of a team in a season (home = `team`, away = `competitor_team`),
  with the arena in `tournament_court.name` and the address in `location`.
- `GET https://mtgame.ru/api/v1/tournament/<id>/rounds/` — round names.
- The tournament id is detected from the team page's server-side state
  (`https://hltr.ru/teams/<team>`), override with `--tournament`.

## Usage

```sh
python parse_hltr.py https://hltr.ru/teams/5337       # regular championship only (default)
python parse_hltr.py 5337 --csv matches_5337.csv --json matches_5337.json
python parse_hltr.py 5337 --all-rounds               # qualification + regular + playoffs
python parse_hltr.py 5337 --all-seasons              # every season of the league
python parse_hltr.py 5337 --include-unplayed         # also scheduled/draft games
```

By default only the round named "Регулярный чемпионат" is reported; other
stages (qualification, playoffs) are skipped unless `--all-rounds` or an
explicit `--round` is given.

Options:

| Flag                 | Meaning                                                        |
| -------------------- | -------------------------------------------------------------- |
| `--tournament ID`    | Season/tournament id instead of auto-detection                 |
| `--round ID`         | Filter one round (1935 regular championship, 1862 qualification) |
| `--all-rounds`       | Every round of the season, not just the regular championship   |
| `--all-seasons`      | Query the whole league instead of one tournament               |
| `--include-unplayed` | Keep `open`/`draft` games (no score yet)                       |
| `--csv PATH`         | Write CSV (UTF-8 BOM, Excel-friendly)                          |
| `--json PATH`        | Write parsed rows as JSON                                      |

## Arena size vs results

hltr.ru does not publish rink dimensions, so `arena_sizes.json` holds the
length × width of each arena with sources and a confidence note. `analyze_arena.py`
joins those with the match results (regular championship by default) and prints:

- record; goals, shots and shots on target as a per-game for/against ratio
  (`Голы ×` etc., 1.00 = parity); shooting % and save % per arena — shots come
  from `mtgame.ru/api/v1/hockey_statistic/?group_by=team&game_id=…`;
- the same aggregated for small (<1600 m²) vs large (≥1600 m²) rinks;
- a home/away control;
- Pearson r of rink area with goal difference and with wins (permutation p-value);
- an exact test of the small-vs-large win-rate split.

```sh
python analyze_arena.py 5337 --csv arena_stats.csv
python analyze_arena.py 5337 --all-rounds
python analyze_arena.py 5337 --per-game    # add a match-by-match shots table
python analyze_arena.py 5337 --no-shots    # skip the per-game stats requests
```

`Броски/игра` and `В створ/игра` are the team's shots parsed from every match
and divided by the number of games played at that arena.

### Chart

```sh
python plot_arena.py 5337
# -> arena_chart.svg + arena_chart.html (open in a browser)
```

Pure-stdlib SVG: left panel plots every match (rink area vs goal difference,
coloured by win/draw/loss, with the least-squares line and Pearson r), right
panel shows win share per arena sorted by area.

## Power play and penalty kill

`special_teams.py` parses realization of power play (большинство) and penalty
kill (меньшинство). Per-game event logs come from
`mtgame.ru/api/v1/tournament_hockey_game/<game_id>/logs/`, team ownership of
`game_user_id` from `/api/v1/tournament_game/<game_id>/users/`, and penalty
minutes from `/api/v1/hockey_statistic/?group_by=team&game_id=…`:

- a PP/PK opportunity is a non-coincidental minor/major/match penalty by the
  opponent (PP) or by the team itself (PK);
- PP goals and shots are log events by the team with `advantage=power_play`;
  PK goals/shots against are the opponent's `power_play` events; shorthanded
  goals are the team's `advantage=shorthanded` goals;
- `Реализ.` in PP = PP goals / PP opportunities;
- `Реализ.` in PK = (PK opportunities − PP goals against) / PK opportunities;
- `Реализ. бросков` = PP goals / PP shots (the API's `pp_goals_percent`).

The script prints season totals, a match-by-match table, and a breakdown by
arena (using `arena_sizes.json` when available).

```sh
python special_teams.py 5337
python special_teams.py 5337 --csv special_teams.csv
python special_teams.py 5337 --all-rounds
python special_teams.py 5337 --penalties
python special_teams.py 5337 --periods
```

`--periods` adds a period-by-period table of goals scored and goals conceded.

### Team report

`team_report.py` is a single command that prints the arena breakdown, a separate
arena win/draw/loss table with rink dimensions (`В`, `Н`, `П`, `В%`, `О` =
points), PP/PK totals and goals by period:

```sh
python team_report.py https://shlmos.ru/team/5320
python team_report.py 5337 --all-rounds
```

## Division-wide special teams

`division_stats.py` pulls every closed game of the team's tournament, parses
both sides' event logs with `special_teams.parse_game` and prints two tables
for all teams of the division, each sorted by its own efficiency:

- **Большинство (PP):** И, В-Н-П, О, PP голы, PP попытки, PP%, Проп. в больш.
  (goals conceded while on the power play = opponent's shorthanded goals);
- **Меньшинство (PK):** И, В-Н-П, О, PK пропущено, PK попытки, PK%,
  Сейвы PK%, SHG (голы в меньшинстве), PIM.

```sh
python division_stats.py https://shlmos.ru/team/5320 --csv division.csv --html division.html
```

## Per-player goals/assists by arena

```sh
python player_arena.py 5337 --csv player_arena.csv
python player_arena.py 5337 --all-rounds
python player_arena.py 5337 --min-points 3
```

Per-game player stats come from
`mtgame.ru/api/v1/hockey_statistic/?group_by=league_player&game_id=…&team_id=…`;
names are resolved via `/api/v1/league_player/<id>/` and cached in
`league_players.json`. Arena cells show absolute `голы+передачи` with the
per-game rate in brackets (divided by the player's games at that arena); `—`
means the player did not appear there. The CSV keeps absolute totals plus
`goals_pg`, `assists_pg`, `points_pg`.

## Output columns

`game_id, date, time, home, away, home_score, away_score, result, status,
round_id, round, tour, division, arena, address, tournament, link`

Times are Moscow (UTC+3); API `datetime` is UTC. `result` is from the point of
view of the requested team: победа / ничья / поражение.

Requires only Python 3.9+ (stdlib).
