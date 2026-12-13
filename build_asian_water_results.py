"""冻结平博初盘水位差推荐，并用赛前归档中的真实赛果结算。

云主机每次采集后运行：把新推荐追加到账本，旧推荐不会被新feed覆盖。
GitHub Actions每小时运行：读取最新赛果，更新已结算明细和待结算状态。

结算只使用推荐冻结时的盘口与买入水位，不使用收盘盘口倒推。
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import asian_water_rules as rules
from asian_water_rules import settle_home

VERSION = "asian-water-results-v1"
BACKTEST = {
    "leagues": 15, "seasons": 7, "n": 6870,
    "effective_win_rate": 55.09, "net_wins": 611.5,
    "positive_seasons": 7, "lowest_season_rate": 51.90,
    "band": "0.20~0.45", "push_excluded": True,
}
RESULT_NAME = {
    1.0: "full_win", 0.5: "half_win", 0.0: "push",
    -0.5: "half_loss", -1.0: "full_loss",
}


CLUB_WORDS = {"fc", "afc", "cf", "sc", "ac", "as", "cd", "sv", "vfl", "vfb", "tsg", "bsc", "club",
              "calcio", "ss", "usk", "krc", "kv", "kaa", "royal", "sporting", "de", "real", "atletico"}


def norm(value) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(value or "").casefold())


def loose_key(value) -> str:
    """去掉 FC/SC 等俱乐部前后缀后的词集合，用于跨源队名兜底匹配。"""
    ascii_name = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().casefold()
    tokens = [token for token in re.split(r"[^0-9a-z]+", ascii_name) if token]
    kept = [token for token in tokens if token not in CLUB_WORDS] or tokens
    return "".join(sorted(kept))


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def item_date(item: dict, generated_at: str = "") -> str:
    if item.get("date"):
        return item["date"]
    # 兼容首版feed的 MM-DD HH:mm；跨年时按feed生成时间推断。
    stamp = str(item.get("kickoff") or "")
    try:
        month, day = int(stamp[0:2]), int(stamp[3:5])
        base = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
        year = base.year
        if base.month == 1 and month == 12:
            year -= 1
        elif base.month == 12 and month == 1:
            year += 1
        return f"{year:04d}-{month:02d}-{day:02d}"
    except (ValueError, TypeError):
        raise ValueError(f"推荐缺少可识别日期：{item}")


def item_key(item: dict) -> str:
    if item.get("match_id"):
        return f"dq:{item['match_id']}"
    return "|".join((item["league"], item["date"], item["home"], item["away"]))


def is_structure_item(item: dict) -> bool:
    """结构档：主让 0.5 + 买客队（客队低水）+ 水位差落在区间内。"""
    try:
        line = float(item["line"]); spread = abs(float(item["spread"]))
    except (KeyError, TypeError, ValueError):
        return False
    return (abs(line - rules.STRUCTURE_LINE) <= rules.EPS
            and item.get("side") == "away"
            and rules.LO - rules.EPS <= spread <= rules.HI + rules.EPS)


def is_quarter_item(item: dict) -> bool:
    try:
        return int(round(abs(float(item["line"])) * 4)) == 1
    except (KeyError, TypeError, ValueError):
        return False


def quarter_move_item(item: dict) -> str | None:
    """临场（最后一次观测）盘口相对初盘的变动；无临场观测返回 None。"""
    final = item.get("final") or {}
    late = final.get("line")
    try:
        open_line = float(item["line"])
        late_line = float(late)
    except (TypeError, ValueError, KeyError):
        return None
    if abs(late_line - open_line) < rules.EPS:
        return "flat"
    if late_line * open_line < 0:
        return "flip"
    return "up" if abs(late_line) > abs(open_line) else "down"


def freeze_item(raw: dict, feed_generated_at: str) -> dict:
    date = item_date(raw, feed_generated_at)
    item = {
        "league": raw["league"], "league_cn": raw.get("league_cn") or raw["league"],
        "date": date, "time": raw.get("time") or str(raw.get("kickoff") or "")[6:],
        "match_id": raw.get("match_id"), "home": raw["home"], "away": raw["away"],
        "line": float(raw["line"]), "spread": float(raw["spread"]),
        "side": raw["side"], "buy_water": float(raw["buy_water"]),
        "other_water": float(raw["other_water"]), "rest": raw.get("rest"),
        "frozen_at": raw.get("frozen_at") or feed_generated_at,
        "final": raw.get("final"), "basis": "open",
        "result": None, "score": None, "profit": None,
    }
    if item["side"] not in {"home", "away"}:
        raise ValueError(f"推荐方向无效：{raw}")
    if item["league"] == "T1" and not is_structure_item(item):
        raise ValueError("土超只能做结构档（主让 0.5 + 客队低水 + 水差 0.20~0.45），其余只能观察")
    item["quarter_dog"] = is_quarter_item(item)
    if item["quarter_dog"]:
        want = "away" if item["line"] < 0 else "home"
        if item["side"] != want:
            raise ValueError(f"0.25档方向必须是受让方：{raw}")
        move = quarter_move_item(item)
        item["quarter_move"] = move
        # 临场盘口未动才计入统计；升盘/降盘/翻向按规则放弃，未下注。
        item["counted"] = move == "flat"
    else:
        item["counted"] = True
        if not item["buy_water"] < item["other_water"]:
            raise ValueError(f"买入方不是低水：{raw}")
    item["key"] = item_key(item)
    return item


def result_index(archive: dict, team_en: dict) -> tuple[dict, dict, set]:
    """索引真实赛果：先用联赛＋北京日期＋英文源队名，再用忽略俱乐部前缀的词集合兜底。"""
    index, loose, postponed = {}, {}, set()
    for record in (archive.get("matches") or {}).values():
        actual = record.get("actual")
        date = str(record.get("kickoff_beijing") or "")[:10] or str((actual or {}).get("date") or "")
        home = record.get("home_source") or team_en.get(record.get("home")) or record.get("home")
        away = record.get("away_source") or team_en.get(record.get("away")) or record.get("away")
        key = (record.get("league_id"), date, norm(home), norm(away))
        lkey = (record.get("league_id"), date, loose_key(home), loose_key(away))
        if record.get("result_status") == "postponed" and not actual:
            postponed.update({key, lkey})
            continue
        if not actual or actual.get("home_goals") is None or actual.get("away_goals") is None:
            continue
        value = {"home_goals": int(actual["home_goals"]), "away_goals": int(actual["away_goals"])}
        # 同一键若出现多条不同比分，不静默选择：标成歧义，结算时跳过。
        for target in (index, loose):
            k = key if target is index else lkey
            target[k] = None if k in target and target[k] != value else value
    return index, loose, postponed


def settle_item(item: dict, actual: dict) -> dict:
    """按初盘锁定值结算（唯一口径）。最终推荐只作提示记录，不改变结算。"""
    hg, ag = actual["home_goals"], actual["away_goals"]
    home_unit = settle_home(hg - ag + item["line"])
    unit = home_unit if item["side"] == "home" else -home_unit
    result = RESULT_NAME[unit]
    profit = unit * item["buy_water"] if unit > 0 else unit
    return {
        **item, "score": f"{hg}-{ag}", "result": result, "basis": "open",
        "final_hint": (item.get("final") or {}).get("verdict"),
        "profit": round(profit, 4), "win_eq": 1.0 if unit == 1 else 0.5 if unit == 0.5 else 0.0,
        "loss_eq": 1.0 if unit == -1 else 0.5 if unit == -0.5 else 0.0,
        "push_eq": 1.0 if unit == 0 else 0.0,
    }


def summarize(items: list[dict], only_counted: bool = False) -> dict:
    settled = [x for x in items if x.get("result")
               and (x.get("counted", True) if only_counted else True)]
    counts = {name: sum(x["result"] == name for x in settled) for name in RESULT_NAME.values()}
    wins = counts["full_win"] + 0.5 * counts["half_win"]
    losses = counts["full_loss"] + 0.5 * counts["half_loss"]
    profit = sum(float(x.get("profit") or 0) for x in settled)
    counted = [x for x in items if x.get("counted", True)]
    basis = counted if only_counted else items
    return {
        "recommended": len(basis), "settled": len(settled),
        "pending": len(basis) - len(settled),
        "excluded": len(items) - len(counted),
        "profit": round(profit, 4), "roi": round(profit / len(settled), 6) if settled else None,
        "effective_win_rate": round(100 * wins / (wins + losses), 4) if wins + losses else None,
        "net_wins": round(wins - losses, 4), **counts,
    }


def build_results(feed: dict, archive: dict, existing: dict | None = None,
                  team_en: dict | None = None, now: datetime | None = None) -> dict:
    team_en = team_en or {}
    frozen = {}
    for old in (existing or {}).get("items", []):
        row = dict(old)
        row.setdefault("quarter_dog", False)   # 已结算或非 0.25 档，保留历史口径
        row.setdefault("counted", True)
        frozen[old["key"]] = row
    for raw in list(feed.get("items", [])) + list(feed.get("quarter_items", [])):
        item = freeze_item(raw, feed.get("generated_at") or "")
        old = frozen.get(item["key"])
        if old is not None and item.get("quarter_dog"):
            # 0.25 档：按受让方，并以临场盘口是否变动决定是否计入统计。
            # 已结算的场次保留当时方向与赔付，只更新提示与"是否计入"标记。
            if old.get("result") is None:
                old.update({"side": item["side"], "buy_water": item["buy_water"],
                            "other_water": item["other_water"]})
            old.update({"final": item.get("final"), "quarter_dog": True,
                        "quarter_move": item.get("quarter_move"),
                        "counted": item.get("counted")})
            continue
        # 已冻结的初盘、方向、水位不得被后续采集覆盖。
        frozen.setdefault(item["key"], item)

    actuals, loose, postponed = result_index(archive, team_en)
    items = []
    for old in frozen.values():
        home_en = team_en.get(old["home"], old["home"])
        away_en = team_en.get(old["away"], old["away"])
        key = (old["league"], old["date"], norm(home_en), norm(away_en))
        actual = actuals.get(key) or loose.get((old["league"], old["date"], loose_key(home_en), loose_key(away_en)))
        if actual:
            item = settle_item(old, actual)
        else:
            # 赛果源短暂缺行时保留已经确认的结算，不回退成待结算。
            item = dict(old)
            item.setdefault("result", None)
            item.setdefault("score", None)
            item.setdefault("profit", None)
            item["status_note"] = "postponed" if key in postponed else None
        items.append(item)
    items.sort(key=lambda x: (x["date"], x["time"], x["league"], x["home"]), reverse=True)
    # 0.25 档单独成组：items 保持"买低水方"口径（下游校验与页面排序不变）。
    regular = [x for x in items if not x.get("quarter_dog")]
    quarters = [x for x in items if x.get("quarter_dog")]
    by_league = {}
    for league in sorted({x["league"] for x in regular}):
        by_league[league] = summarize([x for x in regular if x["league"] == league])
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")
    return {
        "version": VERSION, "generated_at": stamp,
        "rule": {"lo": 0.20, "hi": 0.45, "source": "平博单家初盘", "selection": "买低水方；0.25 档买受让方（临场盘口未动才计入统计）",
                  "settle_basis": "初盘锁定值与初盘水位；开赛前1小时提示只作预警，不参与结算"},
        "backtest": dict(BACKTEST), "summary": summarize(regular),
        "summary_counted": summarize(regular + quarters, only_counted=True),
        "summary_all": summarize(items),
        "quarter_summary": {
            "n": len(quarters),
            "counted": sum(1 for x in quarters if x.get("counted")),
            "excluded": sum(1 for x in quarters if not x.get("counted")),
            "settled": sum(1 for x in quarters if x.get("counted") and x.get("result")),
        },
        "by_league": by_league, "items": regular, "quarter_items": quarters,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--feed", default="data/asian_water.json")
    ap.add_argument("--archive", default="data/prediction_archive.json")
    ap.add_argument("--existing", default="data/asian_water_results.json")
    ap.add_argument("--teams", default="球队中英对照.json")
    ap.add_argument("--out", default="data/asian_water_results.json")
    args = ap.parse_args()
    feed = read_json(Path(args.feed), {})
    archive = read_json(Path(args.archive), {"matches": {}})
    existing = read_json(Path(args.existing), {})
    teams = read_json(Path(args.teams), {})
    result = build_results(feed, archive, existing, teams)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"✓ {out}  推荐{result['summary']['recommended']} / 已结算{result['summary']['settled']} / 待结算{result['summary']['pending']}")


if __name__ == "__main__":
    main()
