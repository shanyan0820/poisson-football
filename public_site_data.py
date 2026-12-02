#!/usr/bin/env python3
"""Build public, presentation-only datasets without private rule parameters."""

import argparse
import copy
import json
import math
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from generate_data import TEAM_ZH

TEAM_SORT_SOURCE = {chinese: source for source, chinese in TEAM_ZH.items()}
UTC = timezone.utc
BEIJING = timezone(timedelta(hours=8))

DISPLAY_NAME = "Market Signal Model"
GRADES = ("S", "A", "B")
COUNT_FIELDS = (
    "n", "unit_profit", "full_win", "half_win", "push",
    "half_loss", "full_loss", "win_loss",
)
FIXTURE_FIELDS = (
    "key", "league_id", "league_name", "home", "away", "home_source",
    "away_source", "kickoff_utc", "kickoff_beijing", "source", "created_at",
    "status", "status_reason", "actual", "asian_handicap", "opening_1x2",
    "ranking", "prediction_window_start", "prediction_window_end",
    "featured_model_id", "featured_prediction", "reference_scores",
)
LIVE_RULE_PREFIX = "fusion-base35-two-layer"
SELECTION_FIELDS = (
    "status", "side", "line", "odds", "ev", "grade", "tracking_eligible",
    "frozen_at", "freeze_status", "settleable", "win_probability",
    "loss_probability", "push_probability", "market", "featured_class",
)
SETTLEMENT_FIELDS = (
    "result", "unit_profit", "win_eq", "loss_eq", "odds", "side", "line",
    "grade", "status", "level", "market",
)
PATTERN_FIELDS = (
    "rule_version", "status", "matched", "side", "line", "odds", "level", "tier",
    "rule_name",
    "n_all", "wr_all", "roi_all", "reason", "tracking_eligible", "handicap_source",
    "rule_count", "confirmation_count", "two_layer", "two_layer_rank_advantage",
    "panshi_hit", "two_layer_ext", "ext_level", "ext_rank_advantage",
    "selection_source", "net_goal", "dual_confirm", "net_goal_conflict",
)
GATE_FIELDS = (
    "status", "level", "recommend_enabled", "pattern_enabled", "t1_enabled",
    "reason", "tier", "side", "n_all", "wr_all", "roi_all",
)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, data):
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


def pick(source, fields):
    if not isinstance(source, dict):
        return source
    return {key: copy.deepcopy(source[key]) for key in fields if key in source}


def sanitize_fixture(fixture):
    public = pick(fixture, FIXTURE_FIELDS)
    if fixture.get("recommendation_selection") is not None:
        public["recommendation_selection"] = pick(
            fixture["recommendation_selection"], SELECTION_FIELDS
        )
    if fixture.get("league_gate") is not None:
        public["league_gate"] = pick(fixture["league_gate"], GATE_FIELDS)
    if fixture.get("pattern_selection") is not None:
        public["pattern_selection"] = pick(fixture["pattern_selection"], PATTERN_FIELDS)
        if not (public["pattern_selection"].get("two_layer")
                or public["pattern_selection"].get("panshi_hit")
                or public["pattern_selection"].get("selection_source") == "net_goal"):
            for key in ("n_all", "wr_all", "roi_all"):
                public["pattern_selection"].pop(key, None)
    settlement = fixture.get("market_settlement") or {}
    public_settlement = {}
    for key in ("recommendation", "integrated", "pattern"):
        if settlement.get(key) is not None:
            public_settlement[key] = pick(settlement[key], SETTLEMENT_FIELDS)
    if public_settlement:
        public["market_settlement"] = public_settlement
    return public


def empty_summary():
    return {key: 0 for key in COUNT_FIELDS}


def add_summary(target, source):
    for key in COUNT_FIELDS:
        target[key] += source.get(key, 0) or 0


def finish_summary(summary):
    result = dict(summary)
    correct = result["full_win"] + 0.5 * result["half_win"]
    decisions = (
        result["full_win"] + result["full_loss"]
        + 0.5 * result["half_win"] + 0.5 * result["half_loss"]
    )
    result["effective_win_rate"] = correct / decisions if decisions else None
    result["roi"] = result["unit_profit"] / result["n"] if result["n"] else None
    return result


def aggregate_grades(rules, definitions):
    grades = {
        grade: {"overall": empty_summary(), "by_league": defaultdict(empty_summary)}
        for grade in GRADES
    }
    for rule_id, market in (rules or {}).items():
        grade = (definitions.get(rule_id) or {}).get("grade")
        if grade not in grades:
            continue
        add_summary(grades[grade]["overall"], market.get("overall") or {})
        for league_id, summary in (market.get("by_league") or {}).items():
            add_summary(grades[grade]["by_league"][league_id], summary)
    return {
        grade: {
            "overall": finish_summary(values["overall"]),
            "by_league": {
                league_id: finish_summary(summary)
                for league_id, summary in values["by_league"].items()
            },
        }
        for grade, values in grades.items()
    }


def build_public_predictions(raw):
    tracking = raw.get("market_tracking") or {}
    public = {
        "public_schema": "market-signal-public-v1",
        "display_name": DISPLAY_NAME,
    }
    for key in (
        "generated_at", "timezone", "target_date", "window_start", "window_end",
        "run_mode", "stat_leagues", "featured_model_id",
    ):
        if key in raw:
            public[key] = copy.deepcopy(raw[key])
    public["models"] = [
        pick(model, ("id", "name", "description")) for model in raw.get("models", [])
    ]
    if raw.get("backtest", {}).get("global"):
        public["backtest"] = {
            "global": [pick(row, ("model_id", "n")) for row in raw["backtest"]["global"]]
        }
    public["market_tracking"] = {
        "grades": aggregate_grades(
            tracking.get("rules"), tracking.get("rule_definitions") or {}
        )
    }
    public["fixtures"] = [sanitize_fixture(row) for row in raw.get("fixtures", [])]
    public["history"] = [sanitize_fixture(row) for row in raw.get("history", [])]
    return public


def bet_summary(rows):
    n = len(rows)
    profit = sum(float(row.get("unit_profit") or 0) for row in rows)
    wins = sum(float(row.get("win_eq") or 0) for row in rows)
    losses = sum(float(row.get("loss_eq") or 0) for row in rows)
    return {
        "n": n,
        "effective_win_rate": wins / (wins + losses) if wins + losses else None,
        "unit_profit": profit,
        "roi": profit / n if n else None,
    }


def build_public_backtest(raw, selections):
    by_season_grade = defaultdict(lambda: defaultdict(list))
    for row in selections:
        grade = row.get("grade")
        if grade in GRADES:
            by_season_grade[row["season"]][grade].append(row)
    seasons = {}
    for season in sorted(by_season_grade):
        seasons[season] = {
            "season": season,
            "grades": {
                grade: bet_summary(by_season_grade[season].get(grade, []))
                for grade in GRADES
            },
        }
    training_rows = [row for row in selections if row.get("season") != "2026-27"]
    holdout_rows = [row for row in selections if row.get("season") == "2026-27"]
    return {
        "public_schema": "market-signal-backtest-v1",
        "display_name": DISPLAY_NAME,
        "generated_at": raw.get("generated_at"),
        "seasons": seasons,
        "combined": {
            "valid_samples": raw["combined"]["valid_samples"],
            "overall": bet_summary(training_rows),
            "grades": {
                grade: bet_summary([row for row in training_rows if row.get("grade") == grade])
                for grade in GRADES
            },
        },
        "full_holdout": {
            "overall": bet_summary(holdout_rows),
            "grades": {
                grade: bet_summary([row for row in holdout_rows if row.get("grade") == grade])
                for grade in GRADES
            },
        },
        "loso": raw.get("loso"),
        "warning": "历史回测不等于网站前瞻实盘；S/A/B 分档仅用于研究与观察，不构成收益保证。",
    }


def latest_noon_cutoff(now):
    """最近一个北京时间12:00，统一转换为UTC。"""
    now_bj = now.astimezone(BEIJING)
    cutoff_bj = datetime.combine(now_bj.date(), time(12, 0), tzinfo=BEIJING)
    if now_bj < cutoff_bj:
        cutoff_bj -= timedelta(days=1)
    return cutoff_bj.astimezone(UTC)


def fusion_summary(rows):
    wins = sum(row["win_eq"] for row in rows)
    losses = sum(row["loss_eq"] for row in rows)
    decisions = wins + losses
    n = len(rows)
    keys = ("full_win", "full_loss", "half_win", "half_loss", "push")
    counts = {key: sum(row["result"] == key for row in rows) for key in keys}
    profit = math.fsum(row["profit"] for row in rows)
    return {
        "n": n, "wins": round(wins, 4), "losses": round(losses, 4),
        "unit_profit": round(profit, 2),
        "effective_win_rate": round(wins / decisions, 4) if decisions else None,
        "roi": round(profit / n, 4) if n else None,
        "net_wins": counts["full_win"] + counts["half_win"] - counts["full_loss"] - counts["half_loss"],
        **counts, "win_loss": 0,
    }


def fusion_live_match(record, rule_version, cutoff):
    from prediction_pipeline import settle_margin
    actual = record.get("actual")
    pattern = record.get("pattern_selection") or {}
    kickoff_text = record.get("kickoff_utc")
    if not actual or not kickoff_text or pattern.get("status") != "candidate":
        return None
    pattern_version = str(pattern.get("rule_version") or "")
    if not (pattern_version == rule_version
            or (pattern_version.startswith(LIVE_RULE_PREFIX)
                and str(rule_version).startswith(LIVE_RULE_PREFIX))):
        return None
    kickoff = datetime.fromisoformat(kickoff_text)
    if kickoff >= cutoff:
        return None
    side, line, odds = pattern.get("side"), pattern.get("line"), pattern.get("odds")
    if side not in {"home", "away"} or line is None or odds is None:
        return None
    margin = actual["home_goals"] - actual["away_goals"]
    if side == "away":
        margin = -margin
    settled = settle_margin(margin, line, odds)
    if settled["unit_profit"] is None:
        return None
    return {
        "key": record.get("key"),
        "date": actual.get("date") or kickoff.astimezone(BEIJING).date().isoformat(),
        "kickoff_utc": kickoff_text, "league_id": record.get("league_id"),
        "league_name": record.get("league_name"),
        "home": TEAM_ZH.get(record.get("home"), record.get("home")),
        "away": TEAM_ZH.get(record.get("away"), record.get("away")),
        "score": f"{actual['home_goals']}-{actual['away_goals']}", "side": side, "line": line,
        "level": pattern.get("level"), "confirmation_count": pattern.get("confirmation_count", 1),
        "rule_name": pattern.get("rule_name"), "two_layer": bool(pattern.get("two_layer")),
        "panshi_hit": bool(pattern.get("panshi_hit")),
        "two_layer_ext": bool(pattern.get("two_layer_ext")),
        "ext_level": pattern.get("ext_level"),
        "ext_rank_advantage": pattern.get("ext_rank_advantage"),
        "two_layer_rank_advantage": pattern.get("two_layer_rank_advantage"),
        "result": settled["result"], "profit": round(settled["unit_profit"], 2),
        "win_eq": settled["win_eq"], "loss_eq": settled["loss_eq"], "push_eq": settled["push_eq"], "odds": odds,
    }


def normalize_fusion_base_match(row):
    row = dict(row)
    row["home"] = TEAM_ZH.get(row["home"], row["home"])
    row["away"] = TEAM_ZH.get(row["away"], row["away"])
    if row.get("result") and row.get("side"):
        return row
    outcome_map = {"全赢": "full_win", "全输": "full_loss", "赢半": "half_win", "输半": "half_loss", "走盘": "push"}
    result = outcome_map[row["outcome"]]
    return {
        "key": row.get("key"), "date": row["date"], "kickoff_utc": row.get("kickoff_utc"),
        "league_id": row.get("league_id") or row.get("league"), "league_name": row["league_name"],
        "home": row["home"], "away": row["away"], "score": row["score"],
        "side": row.get("side") or row.get("selection"),
        "line": row.get("line") if row.get("line") is not None else row.get("home_line"),
        "level": row.get("level") or row.get("grade"), "confirmation_count": row.get("confirmation_count", 1),
        "result": result, "profit": row.get("profit") if row.get("profit") is not None else row.get("unit_profit", 0),
        "win_eq": 1.0 if result == "full_win" else .5 if result == "half_win" else 0.0,
        "loss_eq": 1.0 if result == "full_loss" else .5 if result == "half_loss" else 0.0,
        "push_eq": 1.0 if result == "push" else 0.0, "odds": row.get("odds"),
    }


def update_fusion_report(report, public_records, now):
    """完整赛季累计；每日盘路和明细一起更新，五季历史保持不动。"""
    report = dict(report)
    cutoff = latest_noon_cutoff(now)
    rule_version = report["version"]
    base_matches = [normalize_fusion_base_match(row) for row in report.get("current", {}).get("matches", [])]
    # 2026-12-02 收敛：线上规则只保留两步法（含扩展）与磐石，纯35条基础规则的历史注单不再计入统计。
    def _is_legacy_base_rule(row):
        name = str(row.get("rule_name") or "")
        if row.get("two_layer") or row.get("panshi_hit") or row.get("two_layer_ext"):
            return False
        return "基础规则" in name
    base_matches = [row for row in base_matches if not _is_legacy_base_rule(row)]
    baseline_through = report.get("daily_current", {}).get("baseline_through")
    if not baseline_through:
        baseline_through = max((row["date"] for row in base_matches), default="")
    live = []
    for record in public_records:
        row = fusion_live_match(record, rule_version, cutoff)
        if row is not None and row["date"] > baseline_through:
            live.append(row)
    merged = {row["key"] or (row["date"], row["league_id"], row["home"], row["away"]): row for row in base_matches}
    for row in live:
        merged[row["key"] or (row["date"], row["league_id"], row["home"], row["away"])] = row
    matches = list(merged.values())
    # 按源队名维持基线顺序，中文展示不得改变浮点汇总舍入。
    matches.sort(key=lambda row: (row.get("kickoff_utc") or row["date"], row["league_id"], TEAM_SORT_SOURCE.get(row["home"], row["home"])), reverse=True)
    by_league = defaultdict(list)
    for row in matches:
        by_league[row["league_id"]].append(row)
    current = fusion_summary(matches)
    current["by_league"] = {name: fusion_summary(rows) for name, rows in sorted(by_league.items())}
    current["league_names"] = {row["league_id"]: row["league_name"] for row in matches if row.get("league_id")}
    current["matches"] = matches
    report["current"] = current
    report["cutoff_utc"] = cutoff.isoformat(timespec="seconds")
    report["cutoff"] = cutoff.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M") + "（北京时间）"
    report["grades"] = dict(report["grades"])
    report["grades"].setdefault("S+", {"name": "两步法", "overall": None})
    report["grades"].setdefault("A", {"name": "净胜球", "overall": None})
    for grade in ("S+", "A", "B"):
        grade_rows = [row for row in matches if row.get("level") == grade]
        grade_leagues = defaultdict(list)
        for row in grade_rows:
            grade_leagues[row["league_id"]].append(row)
        report["grades"][grade] = dict(report["grades"][grade])
        report["grades"][grade]["current"] = fusion_summary(grade_rows)
        report["grades"][grade]["current"]["by_league"] = {
            league_id: fusion_summary(rows) for league_id, rows in sorted(grade_leagues.items())}
    for grade in ("S+", "A", "B"):
        grade_rows = [row for row in matches if row.get("level") == grade]
        report["grades"][grade]["current"]["by_source"] = {
            "panshi": fusion_summary([row for row in grade_rows if row.get("panshi_hit")]),
            "two_layer": fusion_summary([row for row in grade_rows if row.get("two_layer")
                                         and not row.get("panshi_hit")]),
            "two_layer_ext": fusion_summary([row for row in grade_rows if row.get("two_layer_ext")]),
        }
    ext_rows = [row for row in matches if row.get("two_layer_ext")]
    ext_leagues = defaultdict(list)
    for row in ext_rows:
        ext_leagues[row["league_id"]].append(row)
    report.setdefault("two_layer_ext", {})
    report["two_layer_ext"]["current"] = fusion_summary(ext_rows)
    report["two_layer_ext"]["current"]["by_league"] = {
        league_id: fusion_summary(rows) for league_id, rows in sorted(ext_leagues.items())}
    report["daily_current"] = {
        "version": "fusion-current-live-v1", "generated_at": now.astimezone(UTC).isoformat(timespec="seconds"),
        "source": "赛前冻结预测归档＋每日真实赛果", "season": "2026-27", "baseline_through": baseline_through,
        "season_matches": len(matches), "live_matches": len(live),
        "note": "仅统计两步法（含17联赛扩展）与磐石；35条基础规则与旧五季统计不参与汇总。",
    }
    return report


def update_fusion_current_files(now=None):
    from prediction_pipeline import dedupe_fixture_records, public_record
    from league_pattern import PATTERN_VERSION
    now = now or datetime.now(UTC)
    archive = read_json("data/prediction_archive.json")
    predictions = read_json("data/predictions.json")
    report = read_json("data/fusion_report.json")
    if report.get("version") != PATTERN_VERSION or report.get("public_schema") != "unified-rules-current-v2":
        report = {
            "public_schema": "unified-rules-current-v2", "version": PATTERN_VERSION,
            "rules": 35, "current": {"matches": []},
            "daily_current": {"baseline_through": ""},
            "grades": {grade: {"name": name} for grade, name in
                       (("S+", "两步法"), ("A", "净胜球"), ("B", "未启用"))},
        }
    report["version"] = PATTERN_VERSION
    report["panshi"] = {
        "name": "磐石（强主四重确认）",
        "seasons": 7, "n": 236, "effective_win_rate": 0.5949,
        "roi": 0.1506, "positive_seasons": 7,
        "note": "磐石独立7季回测（2020-21缺数据，未纳入）；只做模型盘口≤-1.0的强主盘，与两步法几乎不重叠。",
    }
    report["two_layer_ext"] = {
        "name": "两步法扩展（17联赛稳定格＋赛前排名过滤）",
        "version": "two-layer-ext-v1", "leagues": 17, "zones": 11,
        "s_level": 11, "a_level": 0, "b_level": 0,
        "total_n": 4098, "effective_win_rate": 0.5789, "roi": 0.1103,
        "positive_seasons": 11, "seasons": 11,
        "by_level": {
            "S+": {"zones": 11, "n": 4098, "roi": 0.1103, "positive_seasons": 11},
        },
        "note": "扩展规则统一归入S级（与两步法同级），A级留给净胜球规则；占位与10条两步法重复的6条已合并；11季样本内口径，上线后按实盘滚动校验。",
    }
    from league_pattern import NG_ZONES, NG_TOTAL, NG_MIN_PLAYED, NG_VERSION

    report["net_goal"] = {
        "name": "净胜球规则（A级）",
        "version": NG_VERSION, "leagues": 16, "zones": len(NG_ZONES),
        "min_played": NG_MIN_PLAYED, "seasons": NG_TOTAL["seasons"],
        "total_n": NG_TOTAL["n"], "roi": NG_TOTAL["roi"],
        "roi_old": NG_TOTAL["roi_old"], "roi_new": NG_TOTAL["roi_new"],
        "effective_win_rate": NG_TOTAL["effective_win_rate"],
        "positive_seasons": NG_TOTAL["positive_seasons"],
        "rules": [{"name": z["name"], "n": z["n"], "roi": z["roi"],
                   "roi_old": z["roi_old"], "roi_new": z["roi_new"]}
                  for z in NG_ZONES.values()],
        "note": "机构盘精确档位×赛季场均净胜球差分档，双方已赛≥10轮为前置；"
                "净胜球差与排名优势相关性仅0.11，是独立维度，不与两步法合并计算成绩。",
    }
    report["two_layer"] = {
        "name": "两步法（机构档稳定区间＋赛前排名过滤）",
        "seasons": 11, "n": 2003, "effective_win_rate": 0.5816,
        "roi": 0.1254, "positive_seasons": 11,
        "note": "两步法独立11季回测；本赛季S+按同一口径单独累计。",
    }
    frozen_matches = dedupe_fixture_records(list(archive.get("matches", {}).values()))
    records = [public_record(record, predictions.get("featured_model_id", "stable"), now)
               for record in frozen_matches]
    updated = update_fusion_report(report, records, now)
    write_json("data/fusion_report.json", updated)
    print(f"Fusion current season: {updated['current']['n']} matches; cutoff {updated['cutoff']}; "
          f"net wins {updated['current']['net_wins']}.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--predictions", default="data/predictions.json")
    parser.add_argument("--public-output", default="data/public_predictions.json")
    parser.add_argument("--backtest", default="data/exact15_backtest.json")
    parser.add_argument("--selections")
    parser.add_argument("--backtest-output", default="data/market_signal_backtest.json")
    parser.add_argument("--update-fusion-current", action="store_true")
    args = parser.parse_args()

    if args.update_fusion_current:
        update_fusion_current_files()
        return
    write_json(args.public_output, build_public_predictions(read_json(args.predictions)))
    if args.selections:
        write_json(
            args.backtest_output,
            build_public_backtest(read_json(args.backtest), read_json(args.selections)),
        )


if __name__ == "__main__":
    main()
