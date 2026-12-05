"""线上统一规则：两步法（含17联赛扩展）＋磐石；35条基础规则保留代码但不再参与推荐。"""
from __future__ import annotations
import json
from pathlib import Path

from panshi import RULE_ID as PANSHI_RULE_ID, evaluate_panshi

ROOT = Path(__file__).resolve().parent
FIVE = {"E0", "SP1", "D1", "I1", "F1"}
BIG7 = FIVE | {"D2", "E1"}
try:
    RULES = [r for r in json.loads((ROOT / "data/fusion_rules.json").read_text(encoding="utf-8")) if r.get("kind") != "inst"]
except (OSError, ValueError):
    RULES = []
PATTERN_VERSION = f"fusion-base{len(RULES)}-two-layer-ext-strict-v16"
# 2026-12-02 收敛：线上最终只保留两步法（含扩展）与磐石，35条基础规则暂不参与命中。
BASE_RULES_ENABLED = False
PANSHI_ENABLED = False          # 线上只保留两步法与净胜球两套规则
ODDS_FILTER_CAP = 2.10

# ===== 两套线上规则的正式名称与合并汇总（16联赛11季真实亚盘口径）=====
TWO_LAYER_NAME = "双层筛选模型"
NG_NAME = "净胜球错配模型"
TL_TOTAL = {"n": 1344, "wr": 0.4970, "roi": 0.0507, "roi_old": 0.0468, "roi_new": 0.0507,
            "positive_seasons": 6, "seasons": 7, "leagues": 8}
TL_SEASONS = (("2019-20", 143, 0.0576), ("2020-21", 204, 0.0437), ("2021-22", 209, 0.0957),
              ("2022-23", 190, -0.0001), ("2023-24", 248, 0.0275), ("2024-25", 197, 0.0448),
              ("2025-26", 153, 0.1006))
NG_SEASONS = (("2021-22", 466, 0.0901), ("2022-23", 498, 0.0120), ("2023-24", 444, 0.0481),
              ("2024-25", 466, 0.0619), ("2025-26", 442, 0.0049))
# 全部规则合并池（双层+扩展+强队状态+联赛专属两条），同场同向只算一注，反向剔除
POOL_TOTAL = {"n": 3238, "wr": 0.4844, "roi": 0.0767, "positive_seasons": 7, "seasons": 7,
              "leagues": 16, "conflicts": 0}
POOL_SEASONS = (("2019-20", 398, 0.0519), ("2020-21", 490, 0.0834), ("2021-22", 485, 0.0923),
                ("2022-23", 464, 0.0339), ("2023-24", 533, 0.0573), ("2024-25", 469, 0.1119),
                ("2025-26", 399, 0.1088))

TWO_LAYER_VERSION = "two-layer-v3"
TWO_LAYER_ZONES = {
    ("T1", -1): "home",
    ("F2", -3): "home",
    ("SP1", -4): "home",
    ("B1", 0): "away",
    ("I1", 1): "away",
    ("G1", -1): "away",
    ("F1", 1): "away",
    ("E1", -4): "home",
}
TWO_LAYER_RANK_LOW = -999
TWO_LAYER_RANK_HIGH = 5
TWO_LAYER_MIN_PLAYED = 3
TWO_LAYER_EXT_VERSION = "two-layer-ext-v1"
TWO_LAYER_EXT_LEAGUES = 3
TWO_LAYER_EXT = (
    # 7季16联赛真实亚盘口径；三条均经留一与剔除最好一季检验
    {"league": "SP1", "tier": 1, "side": "away", "level": "S+", "n": 118, "wr": 0.559, "roi": 0.0497,
     "positive_seasons": 3, "worst_season": -0.118, "name": "西甲·+1档买客"},
    {"league": "I2", "tier": -3, "side": "home", "level": "S+", "n": 112, "wr": 0.589, "roi": 0.0814,
     "positive_seasons": 6, "worst_season": -0.121, "name": "意乙·-3档买主"},
    {"league": "SC0", "tier": -3, "side": "home", "level": "S+", "n": 94, "wr": 0.596, "roi": 0.0821,
     "positive_seasons": 4, "worst_season": -0.150, "name": "苏超·-3档买主"},
)
TWO_LAYER_EXT_LEVEL_RANK = {"S+": 3, "A": 2, "B": 1}  # 扩展已统一为S+，保留映射供35条链路比较
BY_LEAGUE = {}
for rule in RULES:
    BY_LEAGUE.setdefault(rule["league"], []).append(rule)


def league_gate(league_id: str | None) -> dict:
    supported = bool(BY_LEAGUE.get(league_id) or league_id in BIG7)
    return {"league_id": league_id, "status": "active" if supported else "paused",
            "level": "S+/A", "recommend_enabled": supported,
            "pattern_enabled": supported, "t1_enabled": league_id in {"T1", "I1", "F2", "E0", "P1", "SP1"},
            "reason": "已接入两步法（含17联赛扩展）与磐石；同向一次结算，反向冲突不推荐。" if supported else "该联赛暂无已验证的统一规则，暂停推荐。"}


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


def _professional_reason(side, level, base_hits):
    direction = "主队" if side == "home" else "客队"
    top = max(base_hits, key=lambda r: (r["wr"], r["n"]))
    if top["kind"] == "model":
        basis = "主客场预期进球与实力定价形成持续优势"
    elif top["kind"] == "div":
        basis = "模型强弱关系与机构定价出现同向偏离"
    else:
        basis = "模型盘口与关键盘口阈值完成匹配"
    return f"{basis}，{direction}方向获得35条基础规则支持，列为{level}级推荐。"


STRICT_STATE_NAME = "强队状态模型"
STRICT_STATE_TOTAL = {"n": 310, "wr": 0.5806, "roi": 0.1684, "positive_seasons": 7, "seasons": 7}
STRICT_STATE_SEASONS = (("2019-20", 46, 0.0117), ("2020-21", 41, 0.3404), ("2021-22", 39, 0.1303),
                        ("2022-23", 56, 0.1137), ("2023-24", 56, 0.1129), ("2024-25", 29, 0.3845),
                        ("2025-26", 43, 0.2041))
STRICT_STATE_MIN_PLAYED = 3


def evaluate_strict_state(ranking: dict | None) -> str | None:
    """强队状态规则：主队排名前3 且 主队近3场全胜 且 客队近3场全负 → 买客。

    7季16联赛 310注 ROI+16.84% t=3.44 逐季7/7正；状态门槛单调（主近3胜率 1.0→19.8%、0.33→6.2%）。
    """
    if not ranking:
        return None
    w3h, w3a = ranking.get("home_w3"), ranking.get("away_w3")
    rank_home = ranking.get("home_rank")
    played_home = ranking.get("home_played") or 0
    played_away = ranking.get("away_played") or 0
    if w3h is None or w3a is None or rank_home is None:
        return None
    if min(played_home, played_away) < STRICT_STATE_MIN_PLAYED:
        return None
    if w3h >= 0.999 and w3a <= 0.001 and rank_home <= 3:
        return "away"
    return None


def evaluate_league_specific(league_id: str | None, institution_line: float | None,
                             ranking: dict | None = None) -> dict | None:
    """联赛专属规律（非盘口档为基础，按联赛单独设定，不做统一直盘档）。

    E0：主队近5场积分−客队近5场积分 ∈ [3,7] → 买客。7季560注 ROI+11.3% t=2.99 逐季7/7正，
        状态差0~2/1~4/2~6/3~7/4~8/5~9/6~10 连续单调；换成16联赛同条件合计−1.21%，英超独有。
    I1：主队受让（institution_line≥0.25）→ 买客。7季865注 ROI+6.56% 逐季6/7正，
        四档受0.25/0.5/0.75/1+全正；机制为意甲买主长期被高估（买主全盘−8.59% t=−5.11）。
    """
    if not league_id:
        return None
    if league_id == "I1":
        if institution_line is not None and institution_line >= 0.25:
            return {"side": "away", "rule": "italy_home_underdog_away", "rule_name": "意甲受让买客",
                    "level": "L", "line": institution_line,
                    "reason": f"意甲主队受让{institution_line:+.2f}，历史该形态买客865注ROI+6.56%，买客队。"}
        return None
    if league_id == "E0":
        if not ranking:
            return None
        h5 = ranking.get("home_pts5")
        a5 = ranking.get("away_pts5")
        if h5 is None or a5 is None:
            return None
        diff = h5 - a5
        if 3 <= diff <= 7:
            return {"side": "away", "rule": "epl_form_gap_away", "rule_name": "英超状态差买客",
                    "level": "L", "line": institution_line, "form_gap": diff,
                    "reason": f"英超主队近5场积分领先{diff}分（3~7区间），历史该形态买客560注ROI+11.3%，买客队。"}
        return None
    return None


def evaluate_pattern(league_id: str | None, model_handicap: float | None,
                     institution_line: float | None, elo_difference: float | None = None,
                     home_ev: float | None = None, real_asian: bool = False,
                     ranking: dict | None = None) -> dict:
    base = {"rule_version": PATTERN_VERSION, "status": "skip", "league_id": league_id,
            "side": None, "line": None, "level": None, "reason": None, "matched": False,
            "data_source": "双层筛选模型＋强队状态模型"}
    if model_handicap is None or institution_line is None:
        return {**base, "reason": "缺少模型盘口或可用盘口，无法判定统一规则。"}
    candidates = list(BY_LEAGUE.get(league_id or "", []))
    if league_id in BIG7:
        candidates += BY_LEAGUE.get("BIG7", [])
    if league_id in FIVE:
        candidates += BY_LEAGUE.get("FIVE", [])
    base_hits = [r for r in candidates if _hit(r, model_handicap, institution_line)] if BASE_RULES_ENABLED else []
    ext = evaluate_two_layer_ext(league_id, institution_line, ranking)
    ext_side = ext["side"] if ext.get("status") == "candidate" else None
    strict_side = evaluate_strict_state(ranking)
    panshi = (evaluate_panshi(model_handicap, institution_line, home_ev,
                              elo_difference, real_asian) if PANSHI_ENABLED else None)
    if panshi:
        if base_hits and {r["side"] for r in base_hits} != {"home"}:
            return {**base, "status": "skip", "matched": True, "panshi_hit": True,
                    "rule_count": len(base_hits),
                    "reason": "磐石触发主队强盘信号，但基础规则方向相反，按反向冲突处理，本场不推荐。"}
        if ext_side == "away":
            return {**base, "status": "skip", "matched": True, "panshi_hit": True,
                    "two_layer_ext": True, "ext_conflict": True,
                    "reason": "磐石触发主队强盘信号，但两步法扩展指向客队，按反向冲突处理，本场不推荐。"}
        return {**base, "status": "candidate", "matched": True, "side": "home",
                "line": institution_line, "institution_line": institution_line,
                "level": "S+", "rule_name": panshi["rule_name"],
                "rule_id": PANSHI_RULE_ID,
                "rule_count": 1, "confirmation_count": 4,
                "rule_ids": [PANSHI_RULE_ID], "panshi_hit": True,
                "two_layer_ext": bool(ext_side),
                "ext_rank_advantage": ext.get("rank_advantage") if ext_side else None,
                "elo_difference": elo_difference, "home_ev": home_ev,
                "n_all": panshi["n_all"], "wr_all": panshi["wr_all"],
                "roi_all": panshi["roi_all"], "reason": panshi["reason"]}
    if not base_hits and not ext_side and not strict_side:
        return {**base, "reason": "本场未触发两步法、两步法扩展、强队状态或磐石。"}
    base_sides = {r["side"] for r in base_hits}
    if len(base_sides) > 1:
        return {**base, "reason": "基础规则方向冲突，本场不推荐。", "rule_count": len(base_hits)}
    if base_hits and ext_side and ext_side not in base_sides:
        return {**base, "status": "skip", "matched": True, "rule_count": len(base_hits),
                "two_layer_ext": True, "ext_conflict": True,
                "reason": "基础规则与两步法扩展方向相反，按反向冲突处理，本场不推荐。"}
    if not base_hits:
        cand = []
        if ext_side:
            cand.append(("ext", ext_side))
        if strict_side:
            cand.append(("strict", strict_side))
        if len({s for _, s in cand}) > 1:
            return {**base, "status": "skip", "matched": True,
                    "ext_conflict": True, "strict_conflict": True,
                    "reason": "两步法扩展与强队状态规则方向相反，按反向冲突处理，本场不推荐。"}
        tag, side = cand[0]
        if tag == "strict":
            return {**base, "status": "candidate", "matched": True, "side": side,
                    "line": institution_line if side == "home" else -institution_line,
                    "institution_line": institution_line, "level": "S+",
                    "rule_name": STRICT_STATE_NAME, "rule_id": STRICT_STATE_NAME,
                    "rule_count": 0, "rule_ids": [], "confirmation_count": 1,
                    "panshi_hit": False, "two_layer_ext": False, "strict_state": True,
                    "n_all": STRICT_STATE_TOTAL["n"], "wr_all": STRICT_STATE_TOTAL["wr"],
                    "roi_all": STRICT_STATE_TOTAL["roi"],
                    "reason": (f"主队赛前排名第{ranking.get('home_rank')}位且近3场全胜"
                               f"（近3胜率{ranking.get('home_w3'):.0%}），"
                               f"客队近3场全负（近3胜率{ranking.get('away_w3'):.0%}），"
                               f"强队状态极端占优，按模型买客队。")}
        return {**base, "status": "candidate", "matched": True, "side": ext_side,
                "line": institution_line if ext_side == "home" else -institution_line,
                "institution_line": institution_line, "level": ext["level"],
                "rule_name": ext["rule_name"], "rule_id": ext["rule_name"],
                "rule_count": 0, "rule_ids": [], "confirmation_count": 1,
                "panshi_hit": False, "two_layer_ext": True, "ext_level": ext["level"],
                "ext_rank_advantage": ext.get("rank_advantage"),
                "n_all": ext["n_all"], "wr_all": ext["wr_all"], "roi_all": ext["roi_all"],
                "reason": ext["reason"]}
    side = next(iter(base_sides))
    level = "A" if max(r["wr"] for r in base_hits) >= 55 else "B"
    top = max(base_hits, key=lambda r: (r["wr"], r["n"]))
    n_all, wr_all, roi_all, rule_name = top["n"], top["wr"] / 100, top["roi"] / 100, "35条基础规则"
    rule_ids = [r["id"] for r in base_hits]
    confirmation = 1
    extra = {"two_layer_ext": False}
    if ext_side:
        if TWO_LAYER_EXT_LEVEL_RANK[ext["level"]] > TWO_LAYER_EXT_LEVEL_RANK[level]:
            level = ext["level"]
        rule_name = "35条基础规则＋两步法扩展"
        confirmation = 2
        extra = {"two_layer_ext": True, "ext_level": ext["level"],
                 "ext_rank_advantage": ext.get("rank_advantage"),
                 "ext_rule_name": ext["rule_name"]}
    reason = _professional_reason(side, level, base_hits)
    if ext_side:
        reason += f"｜两步法扩展同向确认（{ext['rule_name']}，排名优势{ext['rank_advantage']:+d}）。"
    return {**base, "status": "candidate", "matched": True, "side": side,
            "line": institution_line if side == "home" else -institution_line,
            "institution_line": institution_line, "level": level, "rule_name": rule_name,
            "rule_id": rule_ids[0], "rule_count": len(base_hits),
            "confirmation_count": confirmation, "rule_ids": rule_ids, "panshi_hit": False,
            "n_all": n_all, "wr_all": wr_all, "roi_all": roi_all,
            "reason": reason, **extra}


def handicap_tier(line: float | None) -> int | None:
    """机构盘档位：T(v)=int(round(v*4))，与研究工作区口径一致。"""
    return None if line is None else int(round(line * 4))


def evaluate_two_layer(league_id: str | None, institution_line: float | None,
                       ranking: dict | None) -> dict:
    """两步法：①联赛机构档稳定区间 ②赛前排名优势上限+5；双方已赛≥3轮为排名有效性前置。"""
    base = {"two_layer_version": TWO_LAYER_VERSION, "status": "skip", "side": None,
            "tier": None, "rank_advantage": None, "rank_diff": None,
            "level": None, "reason": None, "matched": False,
            "scope": "8个联赛固定档位区间＋赛前排名上限过滤"}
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
        return {**base, "reason": f"本方排名优势{advantage:+d}超出上限{TWO_LAYER_RANK_HIGH}，第二步不过。"}
    return {**base, "status": "candidate", "matched": True, "level": "S+",
            "reason": f"机构盘第{tier}档落在{league_id}稳定区间，赛前排名优势{advantage:+d}不超过上限{TWO_LAYER_RANK_HIGH}，两步法通过。"}


def evaluate_two_layer_ext(league_id: str | None, institution_line: float | None,
                           ranking: dict | None = None) -> dict:
    """两步法扩展：3个联赛各自的机构档稳定格＋赛前排名优势上限+5；不设下限、不设赔率第三层。"""
    base = {"ext_version": TWO_LAYER_EXT_VERSION, "status": "skip", "matched": False,
            "side": None, "level": None, "tier": None, "rank_advantage": None,
            "two_layer_ext": True, "rule_name": "两步法扩展", "reason": None}
    if not league_id or institution_line is None:
        return {**base, "reason": "缺少联赛标识或机构盘口，两步法扩展不判定。"}
    tier = int(round(institution_line * 4))
    base["tier"] = tier
    zone = next((z for z in TWO_LAYER_EXT if z["league"] == league_id and z["tier"] == tier), None)
    if zone is None:
        return {**base, "reason": "该联赛该机构档位不在两步法扩展区间内。"}
    side = zone["side"]
    base["side"] = side
    if not ranking:
        return {**base, "reason": "缺少赛前积分榜快照，两步法扩展第二步无法判定。"}
    home_rank, away_rank = ranking.get("home_rank"), ranking.get("away_rank")
    if home_rank is None or away_rank is None:
        return {**base, "reason": "赛前积分榜无双方排名，两步法扩展第二步无法判定。"}
    if min(ranking.get("home_played") or 0, ranking.get("away_played") or 0) < TWO_LAYER_MIN_PLAYED:
        return {**base, "reason": f"双方本赛季已赛不足{TWO_LAYER_MIN_PLAYED}轮，暂不判定。"}
    rank_diff = away_rank - home_rank
    advantage = rank_diff if side == "home" else -rank_diff
    base.update({"rank_diff": rank_diff, "rank_advantage": advantage,
                 "home_rank": home_rank, "away_rank": away_rank})
    if not (TWO_LAYER_RANK_LOW <= advantage <= TWO_LAYER_RANK_HIGH):
        return {**base, "reason": f"本方排名优势{advantage:+d}超出上限{TWO_LAYER_RANK_HIGH}，扩展第二步不过。"}
    return {**base, "status": "candidate", "matched": True, "level": zone["level"],
            "rule_name": f"两步法扩展·{zone['name']}",
            "n_all": zone["n"], "wr_all": zone["wr"], "roi_all": zone["roi"],
            "positive_seasons": zone["positive_seasons"], "worst_season": zone["worst_season"],
            "reason": (f"{zone['name']}：机构盘第{tier}档命中该联赛稳定格，"
                       f"赛前本方排名优势{advantage:+d}不超过上限{TWO_LAYER_RANK_HIGH}，"
                       f"11季{zone['n']}注、胜率{zone['wr'] * 100:.1f}%、ROI{zone['roi'] * 100:+.1f}%。")}


# ===== 净胜球规则（NG-Mismatch，净胜球错配）=====
# 结论来源：16联赛11季真实亚盘回测。机构盘档位 × 赛季场均净胜球差，双方已赛≥10轮。
# 过拟合检验：置换检验5000次随机挑7格新季ROI中位-3.30%、99%分位+1.13%，本规则+5.08%，0次被超越；
# "每年重拟合"只赚+0.87%且8年4亏，固定7条+5.37%且8年全正。11季全正，单季ROI标准差2.79点。
# 已知限制：收益在衰减（2022-26段+3.79%，2025-26单季+1.30%）；1.92水位下约+2.4%。
NG_VERSION = "net-goal-v1"
NG_MIN_PLAYED = 10
NG_LEAGUES = frozenset({"E0", "E1", "D1", "D2", "F1", "F2", "I1", "I2",
                        "SP1", "SP2", "N1", "P1", "B1", "T1", "G1", "SC0"})
# 等级：两步法为 S 级（level "S+"），净胜球规则为 A 级（level "A"）。
# 净胜球规则：2026-12-05 关闭（独占价值 +0.50%、t=0.36，判为噪声）
NG_ENABLED = False
# 净胜球差分档：0=<−0.5  1=−0.5~0  2=0~0.5  3=0.5~1  4=>1
NG_BUCKET_LABELS = ("<−0.5", "−0.5~0", "0~0.5", "0.5~1", ">1")
# (机构档位, 净胜球档) -> 规则。n/roi/旧/新 为已赛≥NG_MIN_PLAYED(10)轮口径，与线上执行门槛一致。
NG_ZONES = {
    (-6, 4): {"side": "away", "name": "让1.5买客·净胜球>1", "n": 613, "roi": 0.0467, "roi_old": 0.0429, "roi_new": 0.0496},
    (0, 2):  {"side": "away", "name": "平手买客·净胜球0~0.5", "n": 976, "roi": 0.0552, "roi_old": 0.0752, "roi_new": 0.0279},
    (-4, 3): {"side": "home", "name": "让1买主·净胜球0.5~1", "n": 759, "roi": 0.0310, "roi_old": 0.0411, "roi_new": 0.0201},
    (1, 1):  {"side": "away", "name": "受让0.25买客·净胜球−0.5~0", "n": 784, "roi": 0.0469, "roi_old": 0.0133, "roi_new": 0.0825},
    (-3, 2): {"side": "home", "name": "让0.75买主·净胜球0~0.5", "n": 1066, "roi": 0.0431, "roi_old": 0.0432, "roi_new": 0.0430},
    (1, 2):  {"side": "away", "name": "受让0.25买客·净胜球0~0.5", "n": 250, "roi": 0.1007, "roi_old": 0.1114, "roi_new": 0.0912},
    (-4, 2): {"side": "away", "name": "让1买客·净胜球0~0.5", "n": 355, "roi": 0.0192, "roi_old": 0.0427, "roi_new": -0.0091},
}
NG_TOTAL = {"n": 4803, "roi": 0.0460, "roi_old": 0.0484, "roi_new": 0.0433,
            "effective_win_rate": 0.5315, "positive_seasons": 11, "seasons": 11, "zones": 7}


def net_goal_bucket(diff: float) -> int:
    """赛季场均净胜球差（主队场均净胜 − 客队场均净胜）分档。"""
    if diff < -0.5:
        return 0
    if diff < 0:
        return 1
    if diff < 0.5:
        return 2
    if diff < 1.0:
        return 3
    return 4


def evaluate_net_goal(league_id: str | None, institution_line: float | None,
                      ranking: dict | None) -> dict:
    """净胜球规则：机构盘精确档位 × 赛季场均净胜球差分档；双方已赛≥10轮为前置。"""
    base = {"ng_version": NG_VERSION, "status": "skip", "matched": False,
            "side": None, "level": "A", "tier": None,
            "gd_pg_home": None, "gd_pg_away": None, "gd_diff": None,
            "bucket": None, "rule_name": "净胜球规则", "net_goal": True, "reason": None}
    if not NG_ENABLED:
        return {**base, "reason": "净胜球规则已下线（独占价值不足，判为噪声）。"}
    if not league_id or league_id not in NG_LEAGUES:
        return {**base, "reason": "该联赛不在净胜球规则覆盖的16个联赛内，不判定。"}
    if institution_line is None:
        return {**base, "reason": "缺少机构盘口，净胜球规则不判定。"}
    tier = handicap_tier(institution_line)
    base["tier"] = tier
    if not ranking:
        return {**base, "reason": "缺少赛前积分榜快照，无法取场均净胜球。"}
    played_home = ranking.get("home_played") or 0
    played_away = ranking.get("away_played") or 0
    if min(played_home, played_away) < NG_MIN_PLAYED:
        return {**base,
                "reason": f"双方已赛不足{NG_MIN_PLAYED}轮（主{played_home}/客{played_away}），净胜球波动过大，净胜球规则不判定。"}
    gd_home = ranking.get("home_gd_pg")
    gd_away = ranking.get("away_gd_pg")
    if gd_home is None or gd_away is None:
        return {**base, "reason": "赛前积分榜缺少进失球数据，无法计算场均净胜球。"}
    diff = gd_home - gd_away
    bucket = net_goal_bucket(diff)
    base.update({"gd_pg_home": round(gd_home, 3), "gd_pg_away": round(gd_away, 3),
                 "gd_diff": round(diff, 3), "bucket": bucket})
    zone = NG_ZONES.get((tier, bucket))
    if zone is None:
        return {**base,
                "reason": f"机构盘第{tier}档＋净胜球差{NG_BUCKET_LABELS[bucket]}不在净胜球规则区间内。"}
    side = zone["side"]
    return {**base, "status": "candidate", "matched": True, "side": side,
            "rule_name": f"净胜球规则·{zone['name']}",
            "n_all": zone["n"], "roi_all": zone["roi"], "roi_old": zone["roi_old"], "roi_new": zone["roi_new"],
            "reason": (f"{zone['name']}：机构盘第{tier}档精确命中，主队场均净胜{gd_home:+.2f}、"
                       f"客队场均净胜{gd_away:+.2f}，差值{diff:+.2f}落在{NG_BUCKET_LABELS[bucket]}档，"
                       f"双方已赛{min(played_home, played_away)}轮满足≥{NG_MIN_PLAYED}轮要求，"
                       f"该格11季{zone['n']}注、ROI{zone['roi'] * 100:+.1f}%。")}
