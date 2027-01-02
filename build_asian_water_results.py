"""冻结平博初盘水位差推荐，并用赛前归档中的真实赛果结算。

云主机每次采集后运行：把新推荐追加到账本，旧推荐不会被新feed覆盖。
GitHub Actions每小时运行：读取最新赛果，更新已结算明细和待结算状态。

结算只使用推荐冻结时的盘口与买入水位，不使用收盘盘口倒推。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import asian_water_rules as rules
import base_pool_rules as bp
import elo_engine
from asian_water_rules import settle_home

VERSION = "asian-water-results-v1"
BACKTEST = {
    "leagues": 15, "seasons": 7, "n": 8481,
    "effective_win_rate": 56.23, "net_wins": 1567.5,
    "positive_seasons": 7, "lowest_season_rate": 53.60,
    "band": "两步法23条候选池（买低水方，初盘盘口结算）", "push_excluded": True,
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


# 采集侧（东球帝）与赛果侧（归档/ESPN）对同一支球队的中文写法常不一致，
# 只用精确中文名或英文词集会漏结算，这里补一层显式别名。
TEAM_ALIAS = {
    "布莱克本流浪者": "Blackburn",
    "博尔顿流浪者": "Bolton",
    "西布朗": "West Brom",
    "尤维斯塔比亚": "Juve Stabia",
    "尤韦斯塔比亚": "Juve Stabia",
    "马德拉国民": "Nacional",
    "葡萄牙国民": "Nacional",
    "ADO海牙": "Den Haag",
    "海牙": "Den Haag",
    "SBV精英": "Excelsior",
    "鹿特丹精英": "Excelsior",
    "沙勒鲁瓦": "Charleroi",
    "威尔郡": "Zulte Waregem",
    "拉路维尔": "RAAL La Louviere",
    "拉卢维耶尔": "RAAL La Louviere",
    "洛默尔": "Lommel SK",
    "Rayo Vallecano": "Vallecano",
    "Athletic Club": "Ath Bilbao",
    "邓迪FC": "Dundee",
    "邓迪": "Dundee",
    "圣米伦": "St Mirren",
    "SK贝弗伦": "Beveren",
    "贝弗伦": "Beveren",
}

SUFFIX_WORDS = ("流浪者", "俱乐部", "竞技", "体育")


def variants(name, team_en: dict | None = None) -> set:
    """同一支球队可能出现的多种写法（原样／映射英文／别名／去掉后缀）。"""
    raw = str(name or "").strip()
    if not raw:
        return set()
    out = {raw}
    for extra in ((team_en or {}).get(raw), TEAM_ALIAS.get(raw)):
        if extra:
            out.add(extra)
    for suffix in SUFFIX_WORDS:
        if len(raw) > len(suffix) and raw.endswith(suffix):
            out.add(raw[: -len(suffix)])
    # 纯中文译名经 norm() 会被清空，不能因此丢弃，否则中文↔中文无法精确比对；
    # 跨源仍靠 norm()/loose_key() 的英文路径兜底。
    return {str(x).strip() for x in out if str(x or "").strip()}


def same_team(a: set, b: set) -> bool:
    if a & b:
        return True
    return any(loose_key(x) == loose_key(y) and norm(x) and norm(y) for x in a for y in b)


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


def freeze_item(raw: dict, feed_generated_at: str) -> dict:
    date = item_date(raw, feed_generated_at)
    item = {
        "league": raw["league"], "league_cn": raw.get("league_cn") or raw["league"],
        "date": date, "time": raw.get("time") or str(raw.get("kickoff") or "")[6:],
        "match_id": raw.get("match_id"), "home": raw["home"], "away": raw["away"],
        "line": float(raw["line"]),
        "spread": None if raw.get("spread") is None else float(raw["spread"]),
        "side": raw.get("side"),
        "buy_water": None if raw.get("buy_water") is None else float(raw["buy_water"]),
        "other_water": None if raw.get("other_water") is None else float(raw["other_water"]),
        "rest": raw.get("rest"),
        "frozen_at": raw.get("frozen_at") or feed_generated_at,
        "final": raw.get("final"), "rule": raw.get("rule"), "basis": "open",
        "elo_diff": raw.get("elo_diff"),
        "result": None, "score": None, "profit": None,
    }
    if item["side"] not in {"home", "away"}:
        if not raw.get("close_only"):
            raise ValueError(f"推荐方向无效：{raw}")
        item["close_only"] = True
    if item["league"] == "T1":
        raise ValueError("土超不进推荐（两步法只做 15 个联赛）")
    if item["side"] in {"home", "away"} and not item["buy_water"] < item["other_water"]:
        raise ValueError(f"买入方不是低水：{raw}")
    item["key"] = item_key(item)
    return item


def result_index(archive: dict, team_en: dict) -> list:
    """索引真实赛果：联赛＋北京日期＋队名多写法，比分冲突时标歧义不静默选择。"""
    rows = []
    for record in (archive.get("matches") or {}).values():
        actual = record.get("actual")
        date = str(record.get("kickoff_beijing") or "")[:10] or str((actual or {}).get("date") or "")
        homes = variants(record.get("home_source"), team_en) | variants(record.get("home"), team_en)
        aways = variants(record.get("away_source"), team_en) | variants(record.get("away"), team_en)
        value = None
        if actual and actual.get("home_goals") is not None and actual.get("away_goals") is not None:
            value = {"home_goals": int(actual["home_goals"]), "away_goals": int(actual["away_goals"])}
        rows.append({
            "league": record.get("league_id"), "date": date,
            "home": homes, "away": aways, "value": value,
            "postponed": record.get("result_status") == "postponed" and value is None,
        })
    return rows


def lookup_actual(rows: list, league, date, home, away, team_en: dict) -> tuple[dict | None, bool, bool]:
    """返回（比分, 是否歧义, 是否改期）。"""
    homes = variants(home, team_en)
    aways = variants(away, team_en)
    hits, postponed = [], False
    for row in rows:
        if row["league"] != league or row["date"] != date:
            continue
        if not (same_team(homes, row["home"]) and same_team(aways, row["away"])):
            continue
        if row["postponed"]:
            postponed = True
            continue
        if row["value"]:
            hits.append(row["value"])
    if not hits:
        return None, False, postponed
    uniq = {(h["home_goals"], h["away_goals"]) for h in hits}
    if len(uniq) > 1:
        return None, True, postponed
    return hits[0], False, postponed


def recount_close_tier(item: dict, fin: dict) -> tuple[str | None, str | None, str | None, str | None]:
    """返回收盘档与实际买入方向。

    新格式（close_version=close-basis-v4-…）的档位、方向由 feed 按现行口径算好，
    这里直接采用，不再二次重算；旧格式仍按历史的 g 口径回放，保证老账不改写。
    """
    if fin.get("close_version") == bp.CLOSE_VERSION and fin.get("tier") in ("buy", "watch"):
        return fin.get("tier"), fin.get("why"), fin.get("close_state"), fin.get("direction")
    code = ((item.get("rule") or {}).get("code") if isinstance(item.get("rule"), dict)
            else item.get("rule"))
    if not code:
        code = fin.get("cell") or None
        if not code:
            m = re.search(r"\b([SD]\d[RG])\b", str(fin.get("why") or ""))
            code = m.group(1) if m else None
    try:
        if fin.get("home_water") is not None and fin.get("away_water") is not None:
            original_buy = float(fin["home_water"] if item["side"] == "home" else fin["away_water"])
            original_other = float(fin["away_water"] if item["side"] == "home" else fin["home_water"])
        else:
            # 兼容旧 feed：旧数据的 side/buy_water 都是初盘推荐方。
            original_buy = float(fin["buy_water"])
            original_other = float(fin["other_water"])
        hint = bp.close_hint(
            original_buy, original_other,
            close_line=None if fin.get("line") is None else float(fin["line"]),
            open_line=None if item.get("line") is None else float(item["line"]),
            cell=code,
            open_buy=None if item.get("buy_water") is None else float(item["buy_water"]),
            rec_side=item.get("side"),
        )
    except (TypeError, ValueError, KeyError):
        return fin.get("tier"), fin.get("why"), fin.get("close_state"), fin.get("direction")
    return hint["tier"], hint["why"], hint.get("state"), hint.get("direction")


def excluded_by_line(item: dict) -> bool:
    """现行宽池剔除 0.75 / 1.25 整档及 2.00 及以上深盘：这类场次一律不进台账。

    只对带规则码的底池推荐生效；旧版无码场次（rule_version=v1-legacy）属另一套历史
    口径，按原样保留，不做追溯删除。
    """
    rule = item.get("rule")
    code = rule.get("code") if isinstance(rule, dict) else rule
    if not code:
        return False
    try:
        a = abs(float(item.get("line")))
    except (TypeError, ValueError):
        return False
    return bp.line_excluded(a)


def settle_close(item: dict, actual: dict) -> dict | None:
    """按结算价结算：新记录用 15 点档采集价（inst15），历史记录仍按收盘价（close）。

    inst15 口径下方向恒为初盘买入方，不做反向；close 口径保留旧的收盘档位回放。
    """
    fin = item.get("final") or {}
    settle = fin.get("settle")
    if settle not in ("close", "inst15") or fin.get("line") is None or fin.get("buy_water") is None:
        return None
    hg, ag = actual["home_goals"], actual["away_goals"]
    if settle == "inst15":
        tier, why, state, direction = "buy", "15 点档结算（方向＝初盘买入方）", None, "same"
        close_side = item.get("side") or fin.get("side")
        version = bp.INST_VERSION
    else:
        tier, why, state, direction = recount_close_tier(item, fin)
        close_side = item.get("side") or fin.get("side")
        if tier == "buy" and direction == "reverse" and item.get("side"):
            close_side = "away" if item["side"] == "home" else "home"
        version = bp.CLOSE_VERSION
    if close_side not in ("home", "away"):
        return None
    if fin.get("home_water") is not None and fin.get("away_water") is not None:
        water = float(fin["home_water"] if close_side == "home" else fin["away_water"])
    elif fin.get("side") == close_side:
        water = float(fin["buy_water"])
    else:
        water = float(fin["other_water"])
    home_unit = settle_home(hg - ag + float(fin["line"]))
    unit = home_unit if close_side == "home" else -home_unit
    return {
        "close_tier": tier, "close_why": why, "close_state": state,
        "close_version": version,
        "close_side": close_side, "close_direction": direction or "watch",
        "close_line": float(fin["line"]),
        "close_water": water, "close_gap": fin.get("close_gap"),
        "close_lead": fin.get("lead_hours"),
        "close_result": RESULT_NAME[unit],
        "close_profit": round(unit * water if unit > 0 else unit, 4),
        "close_win_eq": 1.0 if unit == 1 else 0.5 if unit == 0.5 else 0.0,
        "close_loss_eq": 1.0 if unit == -1 else 0.5 if unit == -0.5 else 0.0,
        "close_push_eq": 1.0 if unit == 0 else 0.0,
    }


def summarize_close(items: list[dict]) -> dict:
    rows = [x for x in items if x.get("close_result")]
    wins = sum(x["close_win_eq"] for x in rows)
    losses = sum(x["close_loss_eq"] for x in rows)
    pushes = sum(x["close_push_eq"] for x in rows)
    counts = {name: sum(x["close_result"] == name for x in rows) for name in RESULT_NAME.values()}
    return {
        "n": len(rows), "effective": round(wins + losses, 4),
        "win_rate": round(100 * wins / (wins + losses), 4) if wins + losses else None,
        "net_wins": round(wins - losses, 4), "push": pushes,
        "profit": round(sum(float(x.get("close_profit") or 0) for x in rows), 4), **counts,
    }


def settle_item(item: dict, actual: dict) -> dict:
    """按初盘锁定值结算（唯一口径）。最终推荐只作提示记录，不改变结算。"""
    hg, ag = actual["home_goals"], actual["away_goals"]
    home_unit = settle_home(hg - ag + item["line"])
    unit = home_unit if item["side"] == "home" else -home_unit
    result = RESULT_NAME[unit]
    profit = unit * item["buy_water"] if unit > 0 else unit
    out = {
        **item, "score": f"{hg}-{ag}", "result": result, "basis": "open",
        "final_hint": (item.get("final") or {}).get("verdict"),
        "profit": round(profit, 4), "win_eq": 1.0 if unit == 1 else 0.5 if unit == 0.5 else 0.0,
        "loss_eq": 1.0 if unit == -1 else 0.5 if unit == -0.5 else 0.0,
        "push_eq": 1.0 if unit == 0 else 0.0,
    }
    close = settle_close(item, actual)
    if close:
        out.update(close)
    return out


def summarize(items: list[dict]) -> dict:
    settled = [x for x in items if x.get("result")]
    counts = {name: sum(x["result"] == name for x in settled) for name in RESULT_NAME.values()}
    wins = counts["full_win"] + 0.5 * counts["half_win"]
    losses = counts["full_loss"] + 0.5 * counts["half_loss"]
    profit = sum(float(x.get("profit") or 0) for x in settled)
    return {
        "recommended": len(items), "settled": len(settled),
        "pending": len(items) - len(settled),
        "profit": round(profit, 4), "roi": round(profit / len(settled), 6) if settled else None,
        "effective_win_rate": round(100 * wins / (wins + losses), 4) if wins + losses else None,
        "net_wins": round(wins - losses, 4), **counts,
    }


RULE_SINCE = "2027-01-02"   # 02 区统计起算日：v5 规则生效日（换规则不混装旧口径）


def in_inst15_scope(item: dict) -> bool:
    """首页「本年度模型赛后统计」（02 区）的入选口径。

    三条件同时满足才算：15 点档结算版本（inst15）、已结算、档位买进（buy），
    且低水方不是让球方（is_giver_low_water）。
    2027-01-02 起 v5：只推 R4 池（坏段观察不推、不进统计），且换规则当日起重新起算，
    不把旧规则（ELO≤−20 单门槛 / 全池 2 星铺量）的场次混进同一块统计。
    """
    if item.get("close_version") != bp.INST_VERSION or item.get("close_tier") != "buy":
        return False
    if not item.get("close_result"):
        return False
    return not bp.is_giver_low_water(item.get("line"), item.get("side"))


def regrade_v5(close_rows: list) -> dict:
    """按现行 v5 规则重判已结算的历史场次（2026-12-06 起的实盘），价格口径允许回退。

    ① 方向恒为初盘买入方（初盘已冻结的方向），低水方为让球方的不推；
    ② R4 三块 ELO 坏段命中不推；
    ③ 价格优先 15 点档（inst15）；没有 15 点档快照的，回退用收盘盘口 + 收盘水位结算（basis=close），
       逐条标 basis，汇总同时给混合口径与两个分口径。
    结果按“买入方视角”重算（不沿用旧双向口径里已反向的记录），保证口径一致。
    注意：ELO 取自当前评分，历史场次属“重判”，不是当时的实盘推荐。
    """
    def resolved(x):
        """按买入方方向重算结算结果：用 close_line + close_water，score 为准。"""
        score = str(x.get("score") or "")
        try:
            hg, ag = [int(v) for v in score.split("-")]
        except (ValueError, AttributeError):
            return None
        side = x.get("side")
        try:
            line = float(x["close_line"])
        except (TypeError, ValueError, KeyError):
            return None
        home_unit = settle_home(hg - ag + line)
        unit = home_unit if side == "home" else -home_unit
        # 水位必须取「买入方（初盘低水方）」在结算档位的那个水位：
        # 旧的收盘双向口径里有反向记录，close_water 记的是对方的水，不能直接用。
        water = None
        fin = x.get("final") or {}
        if fin.get("home_water") is not None and fin.get("away_water") is not None:
            water = fin["home_water"] if side == "home" else fin["away_water"]
        if water is None:
            water = x.get("close_water")
        try: water = float(water)
        except (TypeError, ValueError): return None
        if water <= 0:
            return None
        unit = float(unit)
        try: water = float(water)
        except (TypeError, ValueError): return None
        return {
            "close_result": RESULT_NAME[unit],
            "close_win_eq": 1.0 if unit == 1 else 0.5 if unit == 0.5 else 0.0,
            "close_loss_eq": 1.0 if unit == -1 else 0.5 if unit == -0.5 else 0.0,
            "close_push_eq": 1.0 if unit == 0 else 0.0,
            "close_profit": round(unit * water if unit > 0 else unit, 4),
            "close_water": water,
        }

    rows = []
    for x in close_rows:
        if not x.get("close_result"):
            continue
        try:
            gap = abs(float(x["buy_water"]) - float(x["other_water"]))
            line = float(x["line"])
        except (TypeError, ValueError, KeyError):
            continue
        side = x.get("side")
        if side not in ("home", "away"):
            continue
        if bp.is_giver_low_water(line, side):
            continue
        _abs = None
        try:
            _abs = elo_engine.diff(x["league"], x["home"], x["away"])
        except Exception:
            _abs = None
        elo_buy = x.get("elo_diff")
        if _abs is None or elo_buy is None:
            continue      # 缺 ELO 按“命中 R4”处理，不进重判统计
        buy_abs = _abs[0] if side == "home" else _abs[1]
        stars = bp.tier_of(line, gap, elo_buy, buy_abs, _abs[0] + _abs[1])
        if stars < 3:
            continue
        basis = "inst15" if x.get("close_version") == bp.INST_VERSION else "close"
        fixed = resolved(x)
        if fixed is None:
            continue
        rows.append({**x, **fixed, "v5_stars": stars, "v5_basis": basis})

    summary = summarize_close(rows)
    summary["by_basis"] = {b: summarize_close([r for r in rows if r["v5_basis"] == b])
                           for b in ("inst15", "close")}
    summary["by_stars"] = {str(k): summarize_close([r for r in rows if r["v5_stars"] == k])
                           for k in (3, 4, 5)}
    cols = ("league", "league_cn", "date", "time", "home", "away", "side",
            "close_line", "close_water", "score", "close_result", "v5_stars", "v5_basis")
    items = [{k: r.get(k) for k in cols}
             for r in sorted(rows, key=lambda y: (y["date"], y["time"]), reverse=True)]
    dates = sorted(r["date"] for r in rows)
    return {
        "version": "v5-regrade",
        "rule": "现行规则（底池 v5 + R4 剔除 + 3/4/5 星）重判历史已结算场次",
        "basis": "优先 15 点档价；无 15 点档快照的用收盘盘口+收盘水位替代，逐条标 basis",
        "note": "历史场次为按现行规则重判，非当时实盘；ELO 用当前评分。",
        "scope": {"since": dates[0] if dates else None, "until": dates[-1] if dates else None},
        "summary": summary, "items": items,
    }


def build_results(feed: dict, archive: dict, existing: dict | None = None,
                  team_en: dict | None = None, now: datetime | None = None,
                  line1_ids: set | None = None) -> dict:
    team_en = team_en or {}
    frozen, pending_old = {}, {}
    for old in (existing or {}).get("items", []):
        if old.get("result") is not None:
            # 已结算的台账永不改写，保证历史沉淀。
            frozen[old["key"]] = dict(old)
        else:
            pending_old.setdefault(old["key"], dict(old))
    feed_finals = {}
    close_only = {}
    for raw in list(feed.get("items", [])) + list(feed.get("late_items", [])):
        item = freeze_item(raw, feed.get("generated_at") or "")
        feed_finals[item["key"]] = item.get("final")
        # 只做临场观察（线2）、没有初盘推荐方向的场次：不进初盘台账，只进收盘台账。
        if item.get("close_only") or item.get("side") not in ("home", "away"):
            close_only.setdefault(item["key"], item)
            continue
        # 已冻结的初盘、方向、水位不得被后续采集覆盖。
        frozen.setdefault(item["key"], item)
    # 未结算的旧推荐：新 feed 里没有同一场时继续保留，避免丢记录。
    # 同一 match_id 在 feed 里有更权威的日期（旧采集日志可能把日期写错），以 feed 为准修正，
    # 否则赛果按错日期去查会一直查不到，永远停在待结算。
    mid_date = {}
    for raw in (list(feed.get("items", [])) + list(feed.get("late_items", []))
                + list(feed.get("open_lines", [])) + list(feed.get("watch", []))):
        if raw.get("match_id") and raw.get("date"):
            mid_date[str(raw["match_id"])] = (raw["date"], raw.get("time"))
    for key, item in pending_old.items():
        fix = mid_date.get(str(item.get("match_id") or ""))
        if fix and (item.get("date"), item.get("time")) != fix:
            item = {**item, "date": fix[0], "time": fix[1] or item.get("time")}
        frozen.setdefault(key, item)

    rows = result_index(archive, team_en)
    items = []
    for old in frozen.values():
        # 规则收紧后仍残留的剔除档场次（0.75 / 1.25 / 2.00+）不得继续计入成绩。
        if excluded_by_line(old):
            continue
        # 收盘观测同一份数据源：feed 里的收盘盘口/水位始终以最新 feed 为准（规则改过后由 feed 重判档位），
        # 初盘方向、盘口、买入水位仍冻结在台账，不会被改写。
        alt = feed_finals.get(old["key"])
        if (alt and alt.get("settle") in ("close", "inst15") and old.get("close_result") is None
                and alt.get("line") is not None and alt.get("buy_water") is not None):
            old = {**old, "final": alt}
        actual, ambiguous, postponed = lookup_actual(
            rows, old["league"], old["date"], old["home"], old["away"], team_en)
        if actual:
            item = settle_item(old, actual)
        else:
            # 赛果源短暂缺行时保留已经确认的结算，不回退成待结算。
            item = dict(old)
            item.setdefault("result", None)
            item.setdefault("score", None)
            item.setdefault("profit", None)
            item["status_note"] = "postponed" if postponed else "ambiguous" if ambiguous else None
        item["rule_version"] = "base-pool-v4" if item.get("rule") else "v1-legacy"
        # line1 = 模型推荐线（底池命中且过 ELO 门槛）；首页「本年度模型赛后统计」只统计这一类。
        if line1_ids is not None:
            item["line1"] = str(item.get("match_id") or "") in line1_ids
        items.append(item)
    items.sort(key=lambda x: (x["date"], x["time"], x["league"], x["home"]), reverse=True)
    by_league = {}
    for league in sorted({x["league"] for x in items}):
        by_league[league] = summarize([x for x in items if x["league"] == league])
    # 线2 独立选中、线1 未选的场次：只按收盘价结算进收盘台账。
    extra_close = []
    for it in close_only.values():
        actual, _amb, _post = lookup_actual(
            rows, it["league"], it["date"], it["home"], it["away"], team_en)
        if not actual:
            continue
        base = {**it, "score": f"{actual['home_goals']}-{actual['away_goals']}"}
        settled = settle_close(base, actual)
        if settled:
            extra_close.append({**base, **settled})
    # 同一场次只进收盘台账一次：早期 feed 曾把线2 独立选中场次同时写进 items（side=None）
    # 与 late_items，导致同一场冻结出两行（同向/反向各一条），收盘统计被重复计权。
    # 这里按 key 去重，保留 items（初盘锚定）那条；extra_close 只补真正缺失的场次。
    close_rows, _seen_close = [], set()
    for _row in [x for x in items if x.get("close_result")] + extra_close:
        _key = _row.get("key") or (_row.get("league"), _row.get("date"), _row.get("home"), _row.get("away"))
        if _key in _seen_close:
            continue
        _seen_close.add(_key)
        close_rows.append(_row)
    close_summary = summarize_close(close_rows)
    by_tier = {t: summarize_close([x for x in close_rows if x.get("close_tier") == t])
               for t in ("buy", "watch")}
    cols = ("league", "league_cn", "date", "time", "home", "away",
            "side", "close_side", "close_direction", "close_tier", "close_state",
            "close_line", "close_water", "close_gap", "close_lead", "score",
            "close_result", "close_version", "stars")
    close_items = [{k: x.get(k) for k in cols}
                   for x in sorted(close_rows, key=lambda y: (y["date"], y["time"]), reverse=True)]
    # 赛后统计按「每天 15 点档盘口」结算：只取 inst15 口径、买进且已结算、
    # 且低水方不是让球方（v4 起不再按 ELO 剔人，ELO 只影响星级）。
    inst_all = [x for x in close_rows
                if x.get("close_version") == bp.INST_VERSION and x.get("close_tier") == "buy"
                and x.get("close_result")]
    inst_giver = [x for x in inst_all if bp.is_giver_low_water(x.get("line"), x.get("side"))]
    inst_rows = [x for x in inst_all
                 if in_inst15_scope(x) and (x.get("date") or "") >= RULE_SINCE]
    inst_dates = sorted(x["date"] for x in inst_rows)
    inst_summary = summarize_close(inst_rows)
    inst_items = [{k: x.get(k) for k in cols}
                  for x in sorted(inst_rows, key=lambda y: (y["date"], y["time"]), reverse=True)]
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")
    return {
        "version": VERSION, "generated_at": stamp,
        "rule": {"rule_set": "base-pool-v4（宽池水差＋稳健双向收盘）", "source": "平博单家初盘", "selection": "买低水方（底池初盘）",
                  "settle_basis": "初盘锁定值与初盘水位独立结算；收盘按实际买入方向的收盘盘口与水位独立结算"},
        "backtest": dict(BACKTEST), "summary": summarize(items),
        "by_version": {v: summarize([x for x in items if x.get("rule_version") == v])
                       for v in ("base-pool-v4", "v1-legacy")},
        "by_league": by_league, "items": items,
        "close_basis": {
            "version": bp.CLOSE_VERSION,
            "inst_version": bp.INST_VERSION,
            "settle_basis": "同向买原方向、反向改买对方；均按实际买入方向的收盘盘口 + 收盘水位结算",
            "summary": close_summary, "by_tier": by_tier,
            "by_direction": {d: summarize_close([x for x in close_rows if x.get("close_direction") == d])
                             for d in ("same", "reverse")},
            "items": close_items,
        },
        "regrade_v5": regrade_v5(close_rows),
        "inst15_basis": {
            "version": bp.INST_VERSION,
            "settle_basis": "按每天 15 点档采集的盘口与水位结算，方向恒为初盘买入方",
            "scope": {"since": RULE_SINCE,
                      "excluded_giver": len(inst_giver), "excluded_elo": 0},
            "summary": inst_summary,
            "items": inst_items,
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--feed", default="data/asian_water.json")
    ap.add_argument("--archive", default="data/prediction_archive.json")
    ap.add_argument("--existing", default="data/asian_water_results.json")
    ap.add_argument("--teams", default="球队中英对照.json")
    ap.add_argument("--lock", default="locked_open.csv")
    ap.add_argument("--out", default="data/asian_water_results.json")
    args = ap.parse_args()
    feed = read_json(Path(args.feed), {})
    archive = read_json(Path(args.archive), {"matches": {}})
    existing = read_json(Path(args.existing), {})
    teams = read_json(Path(args.teams), {})
    line1_ids = set()
    lock_path = Path(args.lock)
    if lock_path.exists():
        with lock_path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                if str(row.get("final") or "") == "1" and row.get("match_id"):
                    line1_ids.add(str(row["match_id"]))
    result = build_results(feed, archive, existing, teams, line1_ids=line1_ids or None)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"✓ {out}  推荐{result['summary']['recommended']} / 已结算{result['summary']['settled']} / 待结算{result['summary']['pending']}")


if __name__ == "__main__":
    main()
