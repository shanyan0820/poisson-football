"""磐石＋35条基础规则＋7个正式联赛组合；同向一次结算，双/三重体系确认升S。"""
from __future__ import annotations
import json
from pathlib import Path
from panshi import evaluate_panshi

ROOT = Path(__file__).resolve().parent
FIVE = {"E0", "SP1", "D1", "I1", "F1"}
BIG7 = FIVE | {"D2", "E1"}
try:
    RULES = [r for r in json.loads((ROOT / "data/fusion_rules.json").read_text(encoding="utf-8")) if r.get("kind") != "inst"]
except (OSError, ValueError):
    RULES = []
try:
    PORTFOLIOS = json.loads((ROOT / "data/fusion_portfolio_rules.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    PORTFOLIOS = []
PATTERN_VERSION = f"fusion-panshi-{len(RULES)}-{len(PORTFOLIOS)}-v9"
ODDS_FILTER_CAP = 2.10

TWO_LAYER_VERSION = "two-layer-v3"
TWO_LAYER_ZONES = {
    ("MEX", 1): "home",
    ("T1", -1): "home",
    ("F2", -3): "home",
    ("SP1", -4): "home",
    ("B1", 0): "away",
    ("I1", 1): "away",
    ("G1", -1): "away",
    ("F1", 1): "away",
    ("E1", -4): "home",
    ("RUS", -1): "home",
}
TWO_LAYER_RANK_LOW = -10
TWO_LAYER_RANK_HIGH = 5
TWO_LAYER_MIN_PLAYED = 3
BY_LEAGUE = {}
PORTFOLIO_BY_LEAGUE = {p["league"]: p for p in PORTFOLIOS}
for rule in RULES:
    BY_LEAGUE.setdefault(rule["league"], []).append(rule)


def league_gate(league_id: str | None) -> dict:
    supported = bool(BY_LEAGUE.get(league_id) or PORTFOLIO_BY_LEAGUE.get(league_id) or league_id in BIG7)
    return {"league_id": league_id, "status": "active" if supported else "paused",
            "level": "S/A/B", "recommend_enabled": supported,
            "pattern_enabled": supported, "t1_enabled": league_id in {"T1", "I1", "F2", "E0", "P1", "SP1"},
            "reason": f"已接入磐石、{len(RULES)}条基础规则及{len(PORTFOLIOS)}个正式组合；同向一次结算，反向冲突不推荐。" if supported else "该联赛暂无已验证的融合规则，暂停推荐。"}


def _hit(rule, model, line):
    p, kind, side = rule["params"], rule["kind"], rule["side"]
    if kind == "model":
        return model <= -p["m"] if side == "home" else model >= p["m"]
    if kind == "inst":
        return line <= -p["l"] if side == "home" else line >= p["l"]
    if kind == "div":
        return model - line <= -p["d"] if side == "home" else model - line >= p["d"]
    if abs(line - p["line"]) > 1e-9:
        return False
    return model > p["threshold"] if side == "home" else model <= p["threshold"]


def _portfolio_hit(rule, model, line):
    band = rule["a"]
    if band["type"] == "exact":
        in_band = abs(line - band["value"]) <= 1e-9
    elif band["type"] == "range":
        in_band = (band.get("min") is None or line >= band["min"] - 1e-9) and (band.get("max") is None or line <= band["max"] + 1e-9)
    else:
        in_band = True
    if not in_band:
        return False
    if rule["family"] == "div":
        divergence = model - line
        return divergence <= -rule["d"] + 1e-9 if rule["side"] == "home" else divergence >= rule["d"] - 1e-9
    return model > rule["m"] + 1e-9 if rule["side"] == "home" else model <= rule["m"] + 1e-9


def _professional_reason(side, level, confirmations, base_hits, portfolio_hits, panshi, portfolio):
    direction = "主队" if side == "home" else "客队"
    if confirmations >= 3:
        return f"磐石强度、35条基础规则与联赛专属组合形成三重同向共振。实力差、预期进球结构与市场风险过滤相互印证，{direction}方向具备本轮最完整的支撑结构。"
    if confirmations == 2:
        systems = []
        if panshi:
            systems.append("磐石")
        if base_hits:
            systems.append("基础规则")
        if portfolio_hits:
            systems.append("联赛专属组合")
        return f"{'与'.join(systems)}形成双重同向确认。模型定价与盘口结构没有方向性分歧，{direction}在强度延续与风险收益比两方面同时获得支持。"
    if panshi:
        return "磐石四重确认通过：模型强度、赛前Elo、赔率价值与机构风险过滤共同指向主队，盘口关系未触及风险否决条件。"
    if portfolio_hits:
        return f"{portfolio['league_name']}专属组合显示{direction}在当前盘口区间具备较好的历史适配性。结合本赛季攻防效率与模型强弱关系，列为{level}级推荐。"
    top = max(base_hits, key=lambda r: (r["wr"], r["n"]))
    if top["kind"] == "model":
        basis = "主客场预期进球与实力定价形成持续优势"
    elif top["kind"] == "div":
        basis = "模型强弱关系与机构定价出现同向偏离"
    else:
        basis = "模型盘口与关键盘口阈值完成匹配"
    return f"{basis}，{direction}方向获得基础规则支持。综合双方攻防延续性、盘口位置与五季同类样本表现，列为{level}级推荐。"


def evaluate_pattern(league_id: str | None, model_handicap: float | None,
                     institution_line: float | None, elo_difference: float | None = None,
                     home_ev: float | None = None, real_asian: bool = False) -> dict:
    base = {"rule_version": PATTERN_VERSION, "status": "skip", "league_id": league_id,
            "side": None, "line": None, "level": None, "reason": None, "matched": False,
            "data_source": "磐石＋35条基础规则＋7个正式联赛组合"}
    if model_handicap is None or institution_line is None:
        return {**base, "reason": "缺少模型盘口或可用盘口，无法判定融合规则。"}
    candidates = list(BY_LEAGUE.get(league_id or "", []))
    if league_id in BIG7:
        candidates += BY_LEAGUE.get("BIG7", [])
    if league_id in FIVE:
        candidates += BY_LEAGUE.get("FIVE", [])
    base_hits = [r for r in candidates if _hit(r, model_handicap, institution_line)]
    portfolio = PORTFOLIO_BY_LEAGUE.get(league_id or "")
    portfolio_hits = [r for r in (portfolio or {}).get("rules", []) if _portfolio_hit(r, model_handicap, institution_line)]
    panshi = evaluate_panshi(model_handicap, institution_line, home_ev, elo_difference, real_asian)
    if not base_hits and not portfolio_hits and not panshi:
        return {**base, "reason": f"本场未触发磐石、{len(RULES)}条基础规则或{len(PORTFOLIOS)}个正式组合。"}
    sides = {r["side"] for r in base_hits} | {r["side"] for r in portfolio_hits} | ({"home"} if panshi else set())
    if len(sides) != 1:
        return {**base, "reason": "不同规则体系方向冲突，本场不推荐。", "rule_count": len(base_hits) + len(portfolio_hits) + int(bool(panshi))}
    side = next(iter(sides))
    confirmations = int(bool(base_hits)) + int(bool(portfolio_hits)) + int(bool(panshi))
    level = "S" if panshi or confirmations >= 2 else "A" if portfolio_hits and portfolio["wr"] >= 55 else "B" if portfolio_hits else "A" if max(r["wr"] for r in base_hits) >= 55 else "B"
    if confirmations >= 3:
        n_all, wr_all, roi_all, rule_name = 10, .70, .425, "三重确认"
    elif confirmations == 2:
        n_all, wr_all, roi_all, rule_name = 1954, .5721110779, .0994549642, "双重确认"
    elif panshi:
        n_all, wr_all, roi_all, rule_name = 178, panshi["wr_all"], panshi["roi_all"], panshi["rule_name"]
    elif portfolio_hits:
        n_all, wr_all, roi_all, rule_name = portfolio["n"], portfolio["wr"] / 100, portfolio["roi"] / 100, f"{portfolio['league_name']}正式组合"
    else:
        top = max(base_hits, key=lambda r: (r["wr"], r["n"]))
        n_all, wr_all, roi_all, rule_name = top["n"], top["wr"] / 100, top["roi"] / 100, "35条基础规则"
    rule_ids = ([panshi["rule_id"]] if panshi else []) + [r["id"] for r in base_hits] + [r["id"] for r in portfolio_hits]
    return {**base, "status": "candidate", "matched": True, "side": side,
            "line": institution_line if side == "home" else -institution_line,
            "institution_line": institution_line, "level": level, "rule_name": rule_name,
            "rule_id": panshi["rule_id"] if panshi else rule_ids[0],
            "rule_count": len(base_hits) + len(portfolio_hits) + int(bool(panshi)),
            "confirmation_count": confirmations, "rule_ids": rule_ids,
            "panshi_hit": bool(panshi),
            "n_all": n_all, "wr_all": wr_all, "roi_all": roi_all,
            "reason": _professional_reason(side, level, confirmations, base_hits, portfolio_hits, panshi, portfolio)}


def handicap_tier(line: float | None) -> int | None:
    """机构盘档位：T(v)=int(round(v*4))，与研究工作区口径一致。"""
    return None if line is None else int(round(line * 4))


def evaluate_two_layer(league_id: str | None, institution_line: float | None,
                       ranking: dict | None) -> dict:
    """两步法：①联赛机构档稳定区间 ②赛前排名优势 −10~+5；双方已赛≥3轮为排名有效性前置。"""
    base = {"two_layer_version": TWO_LAYER_VERSION, "status": "skip", "side": None,
            "tier": None, "rank_advantage": None, "rank_diff": None,
            "level": None, "reason": None, "matched": False,
            "scope": "10个联赛固定档位区间＋赛前排名过滤"}
    if not league_id or institution_line is None:
        return {**base, "reason": "缺少联赛标识或机构盘口，两步法不判定。"}
    tier = handicap_tier(institution_line)
    base["tier"] = tier
    side = TWO_LAYER_ZONES.get((league_id, tier))
    if side is None:
        return {**base, "reason": "该联赛该机构档位不在稳定区间内，第一步不过。"}
    if not ranking:
        return {**base, "reason": "缺少赛前积分榜快照，第二步无法判定。"}
    home_rank = ranking.get("home_rank")
    away_rank = ranking.get("away_rank")
    if home_rank is None or away_rank is None:
        return {**base, "reason": "赛前积分榜无双方排名，第二步无法判定。"}
    played_home = ranking.get("home_played") or 0
    played_away = ranking.get("away_played") or 0
    if min(played_home, played_away) < TWO_LAYER_MIN_PLAYED:
        return {**base, "side": side,
                "reason": f"双方本赛季已赛不足{TWO_LAYER_MIN_PLAYED}轮（主{played_home}/客{played_away}），前几轮积分榜噪声大，暂不判定。"}
    rank_diff = away_rank - home_rank
    advantage = rank_diff if side == "home" else -rank_diff
    base.update({"side": side, "rank_diff": rank_diff, "rank_advantage": advantage,
                 "home_rank": home_rank, "away_rank": away_rank})
    if not (TWO_LAYER_RANK_LOW <= advantage <= TWO_LAYER_RANK_HIGH):
        return {**base, "reason": f"本方排名优势{advantage:+d}超出{TWO_LAYER_RANK_LOW}~{TWO_LAYER_RANK_HIGH}区间，第二步不过。"}
    return {**base, "status": "candidate", "matched": True, "level": "S+",
            "reason": f"机构盘第{tier}档落在{league_id}稳定区间，赛前排名优势{advantage:+d}位于{TWO_LAYER_RANK_LOW}~{TWO_LAYER_RANK_HIGH}内，两步法通过。"}
