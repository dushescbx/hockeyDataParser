# Fetch a team's games from the mtgame.ru API.
# Usage: python3 get_data.py
# Set TEAM_ID / TOURNAMENT_ID below, then rerun.

import json
import urllib.request

TOURNAMENT_ID = 4077
TEAM_ID = 5337

url = f"https://mtgame.ru/api/v1/tournament/{TOURNAMENT_ID}/games/?team_id={TEAM_ID}&page=1&size=1"
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; hltr-parser/1.0)"})

with urllib.request.urlopen(req, timeout=30) as r:
    data = json.loads(r.read().decode("utf-8"))

print(type(data).__name__, len(data))
print(data[0]["id"], data[0]["team"]["name"], "vs", data[0]["competitor_team"]["name"])
