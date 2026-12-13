"""学习懂球帝队名与页面队名的对应关系。

用历史采集行（懂球帝队名，北京时间）对当季联赛数据（页面队名，UTC 时间），
只承认"同一联赛 + 同一开赛时间只有这一场"的行，避免同时段多场串号；
再用人工维护的 team_alias_overrides.json 补充译名差异较大的球队。
输出 data/team_aliases.json（双向），供首页把平博初盘挂到页面比赛上。
"""
from __future__ import annotations

import csv
import datetime as dt
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LEAGUES = ROOT / "data" / "leagues.json"
LEDGERS = [ROOT / "yapan_log.csv", ROOT / "locked_open.csv"]
OVERRIDES = ROOT / "team_alias_overrides.json"
OUTPUT = ROOT / "data" / "team_aliases.json"


def _slots(leagues: dict) -> dict:
    out = {}
    for league_id, league in leagues.items():
        for match in league.get("matches", []):
            key = (league_id, match["date"], (match.get("time") or "")[:5])
            out.setdefault(key, []).append(match)
    return out


def learn() -> dict:
    leagues = {l["id"]: l for l in json.loads(LEAGUES.read_text(encoding="utf-8"))["leagues"]}
    slots = _slots(leagues)
    pairs: Counter = Counter()
    for path in LEDGERS:
        if not path.exists():
            continue
        for row in csv.DictReader(path.open(encoding="utf-8-sig")):
            league = leagues.get(row.get("Div"))
            if not league:
                continue
            try:
                kickoff = dt.datetime.fromisoformat(f"{row['Date']}T{row['Time'][:5]}")
            except (KeyError, ValueError):
                continue
            kickoff -= dt.timedelta(hours=8)
            cand = slots.get((row["Div"], kickoff.date().isoformat(), kickoff.strftime("%H:%M")), [])
            if len(cand) != 1:
                continue
            pairs[(row["HomeTeam"], cand[0]["home"])] += 1
            pairs[(row["AwayTeam"], cand[0]["away"])] += 1

    seen: dict = defaultdict(set)
    for (dq, page), _ in pairs.items():
        seen[dq].add(page)
    learned = {dq: next(iter(pages)) for dq, pages in seen.items() if len(pages) == 1}
    return learned


def main() -> None:
    learned = learn()
    overrides = {}
    if OVERRIDES.exists():
        overrides = json.loads(OVERRIDES.read_text(encoding="utf-8"))
    existing = {}
    if OUTPUT.exists():
        existing = json.loads(OUTPUT.read_text(encoding="utf-8"))
    merged = {**existing, **learned, **overrides}
    both = {}
    for dq, page in merged.items():
        both[dq] = page
        both.setdefault(page, dq)
    OUTPUT.write_text(json.dumps(both, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                      encoding="utf-8")
    print(f"ALIAS existing={len(existing)} learned={len(learned)} overrides={len(overrides)} total={len(both)}")


if __name__ == "__main__":
    main()
