"""本赛季（2026-27）全量回测：真实赛果＋真实机构收盘盘口，逐场执行两套线上规则。

数据源：football-data.co.uk 2627 赛季 CSV（FTHG/FTAG 赛果，AHh 收盘亚洲让球）。
口径：与 league_pattern.py 完全同源，直接调用 evaluate_two_layer / evaluate_two_layer_ext
      / evaluate_net_goal；结算用各场真实水位（主队 AvgAHH / 客队 AvgAHA，欧赔联赛用换算赔率），
      无真实水位时才退回 1.92。
"""
from __future__ import annotations

import csv
import io
import json
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from league_pattern import (
    evaluate_strict_state,
    evaluate_two_layer,
    evaluate_two_layer_ext,
)

from odds_to_asian import convert

BASE = Path(__file__).parent
DATA = BASE / "data"
URL = "https://www.football-data.co.uk/mmz4281/2627/{}.csv"
NEW_URL = "https://www.football-data.co.uk/new/{}.csv"
ODDS = 1.92
SEASON_START = "2026-07-01"  # 与历史口径一致：按 8 月起的赛季窗口
CACHE = BASE / "data" / "season_csv_2627"

# 有真实亚洲盘（AHh）的联赛走 mmz4281/2627；其余联赛只有欧赔，按 1X2 换算盘口。
AH_LEAGUES = frozenset({"E0", "E1", "SP1", "SP2", "I1", "I2", "D1", "D2",
                        "F1", "F2", "N1", "B1", "P1", "SC0", "T1", "G1"})


def fetch(league_id: str) -> str:
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"{league_id}.csv"
    if cache.exists() and cache.stat().st_size > 200:
        return cache.read_text(encoding="utf-8-sig", errors="ignore")
    url = URL.format(league_id) if league_id in AH_LEAGUES else NEW_URL.format(league_id)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        text = resp.read().decode("utf-8-sig", errors="ignore")
    if text.strip():
        cache.write_text(text, encoding="utf-8")
    return text


def parse_odds(league_id: str, text: str) -> list[dict]:
    """欧赔联赛：筛本赛季行，用 1X2 收盘欧赔换算盘口。"""
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        if (r.get("Season") or "").strip() not in ("2026/2027", "2026"):
            continue
        home, away = (r.get("Home") or "").strip(), (r.get("Away") or "").strip()
        hg, ag = r.get("HG"), r.get("AG")
        if not (home and away and hg and ag):
            continue
        try:
            hg, ag = int(float(hg)), int(float(ag))
        except ValueError:
            continue
        try:
            d = datetime.strptime((r.get("Date") or "").strip(), "%d/%m/%Y").date().isoformat()
        except ValueError:
            continue
        book = _book(r, BOOK_KEYS)
        line = oh = oa = None
        line_src = None
        if book:
            conv = convert(book)
            if conv:
                line, oh, oa = conv["home_line"], conv["home_odds"], conv["away_odds"]
                line_src = "odds"
        rows.append({"date": d, "home": home, "away": away,
                     "home_goals": hg, "away_goals": ag, "line": line,
                     "home_odds": oh, "away_odds": oa, "line_source": line_src})
    rows.sort(key=lambda x: (x["date"], x["home"]))
    return rows


def _book(r, keysets):
    for ks in keysets:
        try:
            v = {"home": float(r[ks[0]]), "draw": float(r[ks[1]]), "away": float(r[ks[2]])}
            if all(x > 1.0 for x in v.values()):
                return v
        except (KeyError, TypeError, ValueError):
            continue
    return None


BOOK_KEYS = (("AvgCH", "AvgCD", "AvgCA"), ("B365CH", "B365CD", "B365CA"),
             ("PSCH", "PSCD", "PSCA"), ("AvgH", "AvgD", "AvgA"))


def parse(text: str, league_id: str = "") -> list[dict]:
    if league_id and league_id not in AH_LEAGUES:
        return parse_odds(league_id, text)
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        date = (r.get("Date") or "").strip()
        home, away = (r.get("HomeTeam") or "").strip(), (r.get("AwayTeam") or "").strip()
        hg, ag, ah = r.get("FTHG"), r.get("FTAG"), r.get("AHh")
        if not (date and home and away and hg not in (None, "") and ag not in (None, "")):
            continue
        try:
            hg, ag = int(float(hg)), int(float(ag))
        except ValueError:
            continue
        try:
            ah_line = float(ah) if ah not in (None, "") else None
        except ValueError:
            ah_line = None
        ah_h, ah_a = _num(r.get("AvgAHH")), _num(r.get("AvgAHA"))
        if ah_h is None or ah_a is None:
            ah_h, ah_a = _num(r.get("B365AHH")), _num(r.get("B365AHA"))
        book = _book(r, BOOK_KEYS)
        conv = convert(book) if book else None
        if ah_line is not None and ah_h and ah_a:
            line, oh, oa, line_source = ah_line, ah_h, ah_a, "ah"
        elif conv:
            line, oh, oa, line_source = conv["home_line"], conv["home_odds"], conv["away_odds"], "odds"
        else:
            line, oh, oa, line_source = ah_line, ODDS, ODDS, "fallback"
        try:
            d = datetime.strptime(date, "%d/%m/%Y").date().isoformat()
        except ValueError:
            continue
        rows.append({"date": d, "home": home, "away": away,
                     "home_goals": hg, "away_goals": ag, "line": line,
                     "home_odds": oh, "away_odds": oa,
                     "ah_line": ah_line, "line_source": line_source})
    rows.sort(key=lambda x: (x["date"], x["home"]))
    return rows


def _num(v):
    try:
        f = float(v)
        return f if f > 1.0 else None
    except (TypeError, ValueError):
        return None


def settle(margin: float) -> tuple[str, float]:
    """margin>0 偏买对方向。返回 (结果名, 单位盈亏)。"""
    if margin >= 0.5:
        return "full_win", 1.0
    if abs(margin - 0.25) < 1e-9:
        return "half_win", 0.5
    if abs(margin) < 1e-9:
        return "push", 0.0
    if abs(margin + 0.25) < 1e-9:
        return "half_loss", -0.5
    return "full_loss", -1.0


def _w3(t: dict) -> float | None:
    """近3场胜率（平局计0，分母为实际场数）。"""
    r = (t.get("recent") or [])[-3:]
    if not r:
        return None
    return sum(1 for x in r if x) / len(r)


def build_standings(rows: list[dict]) -> list[dict]:
    """逐场前生成赛前积分榜快照（只含截至上一场的赛果）。"""
    table: dict[str, dict] = {}
    snapshots = []
    for m in rows:
        snap = {}
        for side in ("home", "away"):
            team = m[side]
            t = table.setdefault(team, {"pts": 0, "gf": 0, "ga": 0, "pl": 0, "recent": []})
            snap[side] = dict(t)
        ordered = sorted(table.items(),
                         key=lambda kv: (-kv[1]["pts"], -(kv[1]["gf"] - kv[1]["ga"]), -kv[1]["gf"], kv[0]))
        rank = {team: i + 1 for i, (team, _) in enumerate(ordered)}
        n_tab = len(table)
        snapshots.append({
            "home_rank": rank.get(m["home"]), "away_rank": rank.get(m["away"]),
            "home_played": snap["home"]["pl"], "away_played": snap["away"]["pl"],
            "home_gd_pg": (snap["home"]["gf"] - snap["home"]["ga"]) / snap["home"]["pl"] if snap["home"]["pl"] else 0.0,
            "away_gd_pg": (snap["away"]["gf"] - snap["away"]["ga"]) / snap["away"]["pl"] if snap["away"]["pl"] else 0.0,
            "n_tab": n_tab,
            "home_w3": _w3(snap["home"]), "away_w3": _w3(snap["away"]),
        })
        for side, gf, ga in (("home", m["home_goals"], m["away_goals"]),
                             ("away", m["away_goals"], m["home_goals"])):
            t = table[m[side]]
            t["pl"] += 1
            t["gf"] += gf
            t.setdefault("recent", []).append(gf > ga)
            t["ga"] += ga
            t["pts"] += 3 if gf > ga else (1 if gf == ga else 0)
    return snapshots


def settle_side(side: str, line: float, hg: int, ag: int,
                home_odds: float | None = None, away_odds: float | None = None):
    """按真实水位结算，返回 (结果, 单位盈亏)。水位缺失时退回 1.92。"""
    g = -line  # 主队让球为正表示主队受让
    if side == "home":
        margin = (hg - ag) - g
    else:
        margin = (ag - hg) + g
    res, _ = settle(margin)
    odds = (home_odds if side == "home" else away_odds) or ODDS
    if res == "full_win":
        return res, odds - 1.0
    if res == "half_win":
        return res, (odds - 1.0) / 2
    if res == "push":
        return res, 0.0
    if res == "half_loss":
        return res, -0.5
    return res, -1.0


def run(league_ids: list[str], verbose: bool = True) -> dict:
    names = {}
    src_map = {}
    try:
        lj = json.loads((DATA / "leagues.json").read_text(encoding="utf-8"))
        for lg in lj["leagues"]:
            names[lg["id"]] = lg["name"]
            for m in lg["matches"]:
                src_map[(lg["id"], m.get("home_source"))] = m.get("home")
                src_map[(lg["id"], m.get("away_source"))] = m.get("away")
    except Exception:
        pass

    picks = {"S+": [], "A": []}
    no_line = 0
    total_matches = 0
    all_last = ""
    for lid in league_ids:
        try:
            text = fetch(lid)
        except Exception as exc:
            if verbose:
                print(f"  {lid}: 下载失败 {exc}")
            continue
        rows = [r for r in parse(text, lid) if r["date"] >= SEASON_START]
        if not rows:
            continue
        total_matches += len(rows)
        all_last = max(all_last, max(r["date"] for r in rows))
        snaps = build_standings(rows)
        for m, snap in zip(rows, snaps):
            if m["line"] is None:
                no_line += 1
                continue
            ranking = snap
            tl = evaluate_two_layer(lid, m["line"], ranking)
            ext = evaluate_two_layer_ext(lid, m["line"], ranking)
            tl_hit = tl.get("status") == "candidate"
            ext_hit = ext.get("status") == "candidate"
            pick_side = None
            if tl_hit and ext_hit:
                pick_side = tl["side"] if tl["side"] == ext["side"] else None
            elif tl_hit:
                pick_side = tl["side"]
            elif ext_hit:
                pick_side = ext["side"]
            if pick_side:
                res, profit = settle_side(pick_side, m["line"], m["home_goals"], m["away_goals"],
                                          m.get("home_odds"), m.get("away_odds"))
                picks["S+"].append({
                    "date": m["date"], "league_id": lid, "league_name": names.get(lid, lid),
                    "home": src_map.get((lid, m["home"]), m["home"]),
                    "away": src_map.get((lid, m["away"]), m["away"]),
                    "score": f"{m['home_goals']}-{m['away_goals']}",
                    "line": m["line"], "side": pick_side, "result": res, "profit": round(profit, 4),
                    "level": "S+", "source": "two_layer",
                    "line_source": m.get("line_source", "ah"),
                })
            ng_side = evaluate_strict_state(ranking)
            if ng_side:
                res, profit = settle_side(ng_side, m["line"], m["home_goals"], m["away_goals"],
                                          m.get("home_odds"), m.get("away_odds"))
                picks["A"].append({
                    "date": m["date"], "league_id": lid, "league_name": names.get(lid, lid),
                    "home": src_map.get((lid, m["home"]), m["home"]),
                    "away": src_map.get((lid, m["away"]), m["away"]),
                    "score": f"{m['home_goals']}-{m['away_goals']}",
                    "line": m["line"], "side": ng_side, "result": res, "profit": round(profit, 4),
                    "level": "A", "source": "strict", "rule_name": "强队状态模型",
                    "line_source": m.get("line_source", "ah"),
                })
        if verbose:
            print(f"  {lid}: {len(rows)} 场累计 S+ {len(picks['S+'])} / A {len(picks['A'])}")

    def summary(items):
        if not items:
            return {"n": 0, "unit_profit": 0.0, "roi": None, "win_eq": 0.0, "counts": {}}
        n = len(items)
        profit = sum(i["profit"] for i in items)
        counts = {}
        for i in items:
            counts[i["result"]] = counts.get(i["result"], 0) + 1
        win_eq = sum(1.0 if i["profit"] > 0 else 0.5 if i["profit"] == 0.5 else 0.0 for i in items)
        return {"n": n, "unit_profit": round(profit, 2),
                "roi": round(profit / n, 4), "win_eq": round(win_eq / n, 4),
                "counts": counts}

    picks["S+"].sort(key=lambda x: (x["date"], x["league_id"]))
    picks["A"].sort(key=lambda x: (x["date"], x["league_id"]))
    last = max([i["date"] for i in picks["S+"] + picks["A"]], default="")
    return {"season": "2026-27", "fallback_odds": ODDS, "matches": total_matches, "cutoff": last,
            "data_through": all_last,
            "no_line": no_line, "two_layer": summary(picks["S+"]),
            "net_goal": summary(picks["A"]),
            "detail": {"S+": picks["S+"], "A": picks["A"]}}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="写入 data/season_backtest_2627.json")
    parser.add_argument("ids", nargs="*")
    args = parser.parse_args()
    if args.ids:
        ids = args.ids
    else:
        ids = [l["id"] for l in json.loads((DATA / "leagues.json").read_text(encoding="utf-8"))["leagues"]]
    out = run(ids)
    if args.write:
        (DATA / "season_backtest_2627.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "detail"}, ensure_ascii=False, indent=1))
    for lv in ("S+", "A"):
        print(f"--- {lv} 前5场 ---")
        for it in out["detail"][lv][:5]:
            print(" ", it)
