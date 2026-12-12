"""透明的三层加权、样本收缩与独立泊松计算。"""
from __future__ import annotations

from dataclasses import dataclass
from math import exp, factorial, sqrt
from typing import Iterable

WEIGHTS = {"venue": 0.50, "all": 0.40, "recent": 0.10}
PRIOR_MATCHES = 5.0


@dataclass(frozen=True)
class Match:
    competition: str
    home: str
    away: str
    home_goals: int
    away_goals: int
    time: str = ""


def league_baselines(matches: Iterable[Match]) -> dict:
    rows = list(matches)
    if not rows:
        raise ValueError("所选联赛暂无已结束比赛，无法建立联赛基准。")
    n = len(rows)
    mu_home = sum(m.home_goals for m in rows) / n
    mu_away = sum(m.away_goals for m in rows) / n
    if mu_home <= 0 or mu_away <= 0:
        raise ValueError("联赛主客场进球基准异常，暂不计算。")
    return {
        "matches": n,
        "mu_home": mu_home,
        "mu_away": mu_away,
        "mu_team": (mu_home + mu_away) / 2,
    }


def _rate(rows: list[Match], team: str, side: str | None) -> dict:
    gf = ga = 0
    for m in rows:
        is_home = m.home == team
        if side == "home" and not is_home:
            continue
        if side == "away" and is_home:
            continue
        if not is_home and m.away != team:
            continue
        gf += m.home_goals if is_home else m.away_goals
        ga += m.away_goals if is_home else m.home_goals
    n = len(rows) if side is None else sum(
        1 for m in rows
        if (side == "home" and m.home == team) or (side == "away" and m.away == team)
    )
    return {"n": n, "gf": gf, "ga": ga,
            "gf_raw": gf / n if n else 0.0,
            "ga_raw": ga / n if n else 0.0}


def _shrink(value: float, n: int, baseline: float, prior_matches: float = PRIOR_MATCHES) -> float:
    """小样本向联赛均值收缩；先验强度由回测比较，不作为固定真理。"""
    return (n * value + prior_matches * baseline) / (n + prior_matches)


def _layer(rows: list[Match], team: str, side: str | None,
           gf_base: float, ga_base: float, weight: float,
           prior_matches: float = PRIOR_MATCHES) -> dict:
    stat = _rate(rows, team, side)
    n = stat["n"]
    stat["gf_adjusted"] = _shrink(stat["gf_raw"], n, gf_base, prior_matches) if n else gf_base
    stat["ga_adjusted"] = _shrink(stat["ga_raw"], n, ga_base, prior_matches) if n else ga_base
    stat["weight"] = weight
    return stat



def league_points_rate(matches: Iterable[Match]) -> float:
    """联赛平均每队每场积分，用作近况的“一般状态”分界线。"""
    rows = list(matches)
    n = len(rows)
    if not n:
        return 1.35
    draws = sum(1 for m in rows if m.home_goals == m.away_goals)
    # 每场总积分（胜3+负0 或 平1+1）除以 2 才是“每队每场积分”
    return (3 * (n - draws) + 2 * draws) / (2 * n)


def recent_form(matches: list[Match], team: str, count: int = 3) -> dict:
    """取该队最近 count 场（不分主客）的积分与场均积分。"""
    rows = [m for m in matches if m.home == team or m.away == team][-count:]
    points = 0
    for m in rows:
        if m.home == team:
            gf, ga = m.home_goals, m.away_goals
        else:
            gf, ga = m.away_goals, m.home_goals
        points += 3 if gf > ga else (1 if gf == ga else 0)
    n = len(rows)
    return {"n": n, "points": points, "ppg": points / n if n else None}



def _form_factor(league_matches: list[Match], team: str,
                 form_k: float | None, form_matches: int = 3,
                 form_metric: str = "points", form_defense: bool = False,
                 form_clamp: tuple[float, float] = (0.80, 1.20)) -> dict:
    """近况修正系数。

    points ：1 + k ×（近况场均积分 − 联赛平均每队每场积分）（乘法，旧口径）
    goals  ：1 + k ×（近况场均进球 ÷ 联赛平均每队每场进球 − 1）（乘法，旧口径）
    points4：加法口径——以“1 胜 1 平 1 负 = 4 分”为中间线，
             Δ = k ×（近况积分 − 4）/4，夹在 ±k 球内；
             全负 −k 球、4 分不动、全胜 +k 球；最终 λ = 基础 λ + Δ
    """
    form = recent_form(league_matches, team, form_matches)
    neutral_ppg = league_points_rate(league_matches)
    rows = [m for m in league_matches if m.home == team or m.away == team][-form_matches:]
    scored = 0
    for m in rows:
        scored += m.home_goals if m.home == team else m.away_goals
    form["gf_ppg"] = scored / len(rows) if rows else None
    neutral_gf = (sum(m.home_goals + m.away_goals for m in league_matches)
                  / (2 * len(league_matches))) if league_matches else 1.35
    form.update({"neutral_ppg": neutral_ppg, "neutral_gf": neutral_gf,
                 "factor": 1.0, "factor_def": 1.0, "form_k": form_k or 0.0,
                 "form_metric": form_metric})
    if not form_k:
        return form
    if form_metric == "goals":
        if form["gf_ppg"] is None or not neutral_gf:
            return form
        raw = form["gf_ppg"] / neutral_gf - 1
    else:
        if form["ppg"] is None:
            return form
        raw = form["ppg"] - neutral_ppg
    low, high = form_clamp
    if form_metric == "points4":
        # 直接按“1 胜 1 平 1 负 = 4 分”定状态，加减固定球数，不再乘联赛均值
        ppg = form.get("ppg")
        if ppg is None:
            return form
        # 3 场 4 分 = 场均 1.333 分为中间线，按满刻度（3 胜或 3 负）归一
        raw = (ppg - 4 / 3) / (4 / 3)
        form["raw"] = raw
        form["delta"] = max(-form_k, min(form_k, form_k * raw))
        form["factor"] = 1.0
        form["factor_def"] = 1.0
        form["form_defense"] = form_defense
        return form
    form["factor"] = max(low, min(high, 1 + form_k * raw))
    form["factor_def"] = (max(low, min(high, 1 - form_k * raw)) if form_defense else 1.0)
    form["form_defense"] = form_defense
    form["raw"] = raw
    return form


def team_profile(league_matches: list[Match], team: str, side: str,
                 baselines: dict, weights: dict | None = None,
                 prior_matches: float = PRIOR_MATCHES, recent_matches: int = 3,
                 blend: float | None = None, form_k: float | None = None,
                 form_matches: int = 3, form_metric: str = "points",
                 form_defense: bool = False,
                 form_clamp: tuple[float, float] = (0.80, 1.20)) -> dict:
    """side 为本场角色：主队只取历史主场，客队只取历史客场。

    blend 不为 None 时改用“同主客为底、全部样本按系数微调”的算法：
    基础是同主客攻防率，全部样本率以 blend 为权重叠加，近况层不再单独计入。

    form_k 不为 None 时再用最近 form_matches 场积分修正进攻端预期进球：
    近况场均积分高于联赛平均则上调，低于则下调，正好持平则不动。
    """
    weights = weights or WEIGHTS
    venue_side = "home" if side == "home" else "away"
    if venue_side == "home":
        venue_rows = [m for m in league_matches if m.home == team]
    else:
        venue_rows = [m for m in league_matches if m.away == team]
    all_rows = [m for m in league_matches if m.home == team or m.away == team]
    recent_rows = all_rows[-recent_matches:]
    if not all_rows:
        raise ValueError(f"没有读取到 {team} 的所选联赛比赛。")

    if side == "home":
        venue_gf_base, venue_ga_base = baselines["mu_home"], baselines["mu_away"]
    else:
        venue_gf_base, venue_ga_base = baselines["mu_away"], baselines["mu_home"]
    overall = baselines["mu_team"]
    layers = {
        "venue": _layer(venue_rows, team, None, venue_gf_base, venue_ga_base, weights.get("venue", 0.0), prior_matches),
        "all": _layer(all_rows, team, None, overall, overall, weights.get("all", 0.0), prior_matches),
        "recent": _layer(recent_rows, team, None, overall, overall, weights.get("recent", 0.0), prior_matches),
    }
    if blend is not None:
        venue, overall_layer = layers["venue"], layers["all"]
        gf = (1 - blend) * venue["gf_adjusted"] + blend * overall_layer["gf_adjusted"]
        ga = (1 - blend) * venue["ga_adjusted"] + blend * overall_layer["ga_adjusted"]
        return {"name": team, "side": side, "gf": gf, "ga": ga,
                "layers": {"venue": venue, "all": {**overall_layer, "weight": blend}},
                "blend": blend, "form": None}
    gf = sum(v["gf_adjusted"] * v["weight"] for v in layers.values())
    ga = sum(v["ga_adjusted"] * v["weight"] for v in layers.values())
    return {"name": team, "side": side, "gf": gf, "ga": ga, "layers": layers, "form": None}


def _poisson_matrix(lambda_home: float, lambda_away: float,
                    dixon_coles_rho: float | None = None) -> tuple[list[list[float]], int]:
    max_goals = max(10, int(max(lambda_home, lambda_away) + 6 * sqrt(max(lambda_home, lambda_away)) + 4))
    hp = [exp(-lambda_home) * lambda_home ** i / factorial(i) for i in range(max_goals + 1)]
    ap = [exp(-lambda_away) * lambda_away ** i / factorial(i) for i in range(max_goals + 1)]
    matrix = [[h * a for a in ap] for h in hp]
    if dixon_coles_rho is not None:
        rho = dixon_coles_rho
        adjustments = {
            (0, 0): 1 - lambda_home * lambda_away * rho,
            (0, 1): 1 + lambda_home * rho,
            (1, 0): 1 + lambda_away * rho,
            (1, 1): 1 - rho,
        }
        for (h, a), factor in adjustments.items():
            if factor < 0:
                raise ValueError("Dixon-Coles 参数导致负概率")
            matrix[h][a] *= factor
    return matrix, max_goals


def poisson_forecast(lambda_home: float, lambda_away: float,
                     dixon_coles_rho: float | None = None) -> dict:
    if not (0.05 <= lambda_home <= 8 and 0.05 <= lambda_away <= 8):
        raise ValueError("预期进球超出合理计算区间，请检查源数据或样本。")
    matrix, max_goals = _poisson_matrix(lambda_home, lambda_away, dixon_coles_rho)
    home_win = draw = away_win = over15 = over25 = over35 = btts = 0.0
    scores = []
    for h, row in enumerate(matrix):
        for a, probability in enumerate(row):
            if h > a:
                home_win += probability
            elif h == a:
                draw += probability
            else:
                away_win += probability
            if h + a > 1.5:
                over15 += probability
            if h + a > 2.5:
                over25 += probability
            if h + a > 3.5:
                over35 += probability
            if h > 0 and a > 0:
                btts += probability
            scores.append({"home": h, "away": a, "probability": probability})
    scores.sort(key=lambda x: x["probability"], reverse=True)
    coverage = sum(sum(row) for row in matrix)
    return {
        "home_win": home_win,
        "draw": draw,
        "away_win": away_win,
        "over15": over15,
        "over25": over25,
        "over35": over35,
        "btts": btts,
        "top_scores": scores[:8],
        "coverage": coverage,
        "max_goals_calculated": max_goals,
    }


def analyze(league_matches: list[Match], home: str, away: str,
            weights: dict | None = None, prior_matches: float = PRIOR_MATCHES,
            recent_matches: int = 3, dixon_coles_rho: float | None = None,
            baseline_only: bool = False, blend: float | None = None,
            form_k: float | None = None, form_matches: int = 3,
            form_metric: str = "points", form_defense: bool = False,
            form_clamp: tuple[float, float] = (0.80, 1.20)) -> dict:
    weights = weights or WEIGHTS
    baselines = league_baselines(league_matches)
    if baseline_only:
        lambda_home, lambda_away = baselines["mu_home"], baselines["mu_away"]
        home_profile = away_profile = None
    else:
        home_profile = team_profile(league_matches, home, "home", baselines, weights, prior_matches,
                                    recent_matches, blend, form_k, form_matches, form_metric,
                                    form_defense, form_clamp)
        away_profile = team_profile(league_matches, away, "away", baselines, weights, prior_matches,
                                    recent_matches, blend, form_k, form_matches, form_metric,
                                    form_defense, form_clamp)
        # 第一步：同主客（收缩后）算各自的基础预期进球
        base_home = home_profile["gf"] * away_profile["ga"] / baselines["mu_home"]
        base_away = away_profile["gf"] * home_profile["ga"] / baselines["mu_away"]
        # 第二步：近 3 场状态各自修正自己的基础预期进球
        home_form = _form_factor(league_matches, home, form_k, form_matches,
                                 form_metric, form_defense, form_clamp)
        away_form = _form_factor(league_matches, away, form_k, form_matches,
                                 form_metric, form_defense, form_clamp)
        home_profile["form"] = home_form
        away_profile["form"] = away_form
        home_profile["base_expected_goals"] = base_home
        away_profile["base_expected_goals"] = base_away
        if form_metric == "points4":
            lambda_home = base_home + home_form.get("delta", 0.0)
            lambda_away = base_away + away_form.get("delta", 0.0)
        else:
            lambda_home = base_home * home_form["factor"]
            lambda_away = base_away * away_form["factor"]
        # 极少数球队同主客样本过少时，夹到泊松可算区间，避免整场预测缺失
        lambda_home = max(0.05, min(8.0, lambda_home))
        lambda_away = max(0.05, min(8.0, lambda_away))
    return {
        "expected_goals": {"home": lambda_home, "away": lambda_away},
        "baselines": baselines,
        "home_profile": home_profile,
        "away_profile": away_profile,
        "forecast": poisson_forecast(lambda_home, lambda_away, dixon_coles_rho),
        "base_expected_goals": {"home": locals().get("base_home"), "away": locals().get("base_away")},
        "parameters": {"weights": weights, "prior_matches": prior_matches, "blend": blend,
                       "recent_matches": recent_matches, "dixon_coles_rho": dixon_coles_rho,
                       "form_k": form_k, "form_matches": form_matches,
                       "form_metric": form_metric, "form_defense": form_defense,
                       "form_clamp": list(form_clamp),
                       "baseline_only": baseline_only,
                       "model": "独立泊松；三层数据先分别收缩，再加权"},
    }
