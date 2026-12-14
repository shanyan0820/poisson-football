"""两步法规则模块（第一步 23 条候选池 + 第二步 21 项临场提示）

第一步：初盘命中 23 条之一 -> 推荐，方向买低水方，结算按初盘。
第二步：收盘盘口/水位变化 -> 维持 / 放弃 / 反手 提示。仅提示，不改结算。

口径：
  q      = |line| / 0.25
  giver  = 'home' if line<0 else 'away'
  is_giver = 让球方是否为低水方
  sp     = |主水位 - 客水位|
"""
from __future__ import annotations

EPS = 1e-9

# (规则号, q, 让球方, 让方低水?, 水差下限, 水差上限 or None=无上限)
RULES23 = [
    (1, 1, 'home', False, 0.25, None),
    (2, 1, 'home', True, 0.25, None),
    (3, 1, 'away', False, 0.40, None),
    (4, 1, 'away', True, 0.15, 0.30),
    (5, 2, 'home', False, 0.10, None),
    (6, 2, 'home', True, 0.25, None),
    (7, 2, 'away', False, 0.15, None),
    (8, 2, 'away', True, 0.20, 0.30),
    (9, 3, 'home', False, 0.20, 0.25),
    (10, 3, 'home', False, 0.30, None),
    (11, 3, 'home', True, 0.15, 0.25),
    (12, 3, 'away', False, 0.10, None),
    (13, 3, 'away', True, 0.10, 0.20),
    (14, 4, 'home', False, 0.25, None),
    (15, 4, 'home', True, 0.10, 0.15),
    (16, 4, 'home', True, 0.30, None),
    (17, 4, 'away', False, 0.10, None),
    (18, 4, 'away', True, 0.10, 0.25),
    (19, 5, 'away', False, 0.10, 0.20),
    (20, 6, 'home', False, 0.10, None),
    (21, 6, 'away', False, 0.20, None),
    (22, 6, 'away', True, 0.10, None),
    (23, 7, 'home', False, 0.10, 0.40),
]

SP_MIN = 0.10          # 第一步全局水差下限
LEAGUES15 = {'E0','E1','SP1','SP2','I1','I2','D1','D2','F1','F2','N1','P1','B1','SC0','G1'}

# ---------------------------------------------------------------- 第一步

def match_rule(line: float, home_water: float, away_water: float) -> int | None:
    """命中 23 条之一返回规则号，否则 None。"""
    if abs(line) < EPS:
        return None
    sp = abs(home_water - away_water)
    if sp < SP_MIN - EPS:
        return None
    q = int(round(abs(line) * 4))
    giver = 'home' if line < 0 else 'away'
    is_giver = (home_water < away_water - EPS) if giver == 'home' else (away_water < home_water - EPS)
    for no, qq, gv, idv, lo, hi in RULES23:
        if qq != q or gv != giver or idv != is_giver:
            continue
        if sp < lo - EPS:
            continue
        if hi is not None and sp >= hi - EPS:
            continue
        return no
    return None


def judge(league: str, line: float, home_odds: float, away_odds: float,
          rest_days: int | None = None) -> dict:
    """第一步判定。rest_days 保留签名但不再过滤（23 条统计口径不含休息日）。"""
    if league not in LEAGUES15:
        return {'status': 'league', 'rule': None, 'side': None}
    if abs(line) < EPS:
        return {'status': 'no_line', 'rule': None, 'side': None}
    hw, aw = home_odds - 1.0, away_odds - 1.0
    if hw <= 0 or aw <= 0:
        return {'status': 'no_odds', 'rule': None, 'side': None}
    no = match_rule(line, hw, aw)
    if no is None:
        return {'status': 'no_rule', 'rule': None, 'side': None}
    side = 'home' if hw < aw - EPS else 'away'
    return {'status': 'ok', 'rule': no, 'side': side, 'line': line,
            'buy_water': hw if side == 'home' else aw,
            'other_water': aw if side == 'home' else hw,
            'spread': abs(hw - aw)}

# ---------------------------------------------------------------- 第二步

# 状态型：规则号 -> {(盘向, 水向): 'maintain'|'reverse'}
STATES = {
    1: {('flat','up'): 'maintain', ('flat','down'): 'maintain', ('flat','flat'): 'maintain'},
    2: {('flat','up'): 'maintain'},
    4: {('flat','up'): 'maintain'},
    5: {('flat','up'): 'maintain'},
    6: {('flat','up'): 'maintain'},
    11: {('flat','down'): 'maintain'},
    12: {('down','up'): 'maintain'},
    13: {('flat','up'): 'maintain'},
    14: {('flat','up'): 'maintain'},
    18: {('flat','up'): 'maintain', ('up','up'): 'reverse'},
    20: {('flat','down'): 'maintain'},
    23: {('flat','up'): 'maintain'},
}
# 整条型：不看收盘状态，命中即维持
WHOLE = {8, 9, 15, 19, 21, 22}
# 第一步既有的 5 条不执行（第二步无项）
NO_EXEC = {3, 7, 10, 16, 17}


def moves(open_line: float, late_line: float, open_buy: float, late_buy: float) -> tuple[str, str]:
    """返回 (盘向, 水向)。盘向: flat/up/down/flip；水向: up/down/flat（按我方水位）"""
    if abs(late_line - open_line) < EPS:
        pm = 'flat'
    elif late_line * open_line < 0:
        pm = 'flip'
    elif abs(late_line) > abs(open_line) + EPS:
        pm = 'up'
    else:
        pm = 'down'
    d = late_buy - open_buy
    wm = 'up' if d > 0.005 + EPS else ('down' if d < -0.005 - EPS else 'flat')
    return pm, wm


def hint_label(tier: str, buy_team: str, other_team: str) -> str:
    """卡片文案：维持/反手写明球队，放弃直接写放弃。"""
    if tier == 'maintain':
        return f'维持 {buy_team}'
    if tier == 'reverse':
        return f'反手 {other_team}'
    return '放弃'


def late_hint(rule_no: int | None, open_line: float, late_line: float,
              open_buy: float, late_buy: float,
              buy_team: str | None = None, other_team: str | None = None) -> dict:
    """第二步临场提示：maintain / drop / reverse。给了队名就带 label。"""
    if rule_no is None or rule_no in NO_EXEC:
        tier, why = 'drop', '该规则无可用收盘状态'
    elif rule_no in WHOLE:
        tier, why = 'maintain', '整条型规则，不看收盘状态'
    else:
        pm, wm = moves(open_line, late_line, open_buy, late_buy)
        act = STATES.get(rule_no, {}).get((pm, wm))
        if act == 'maintain':
            tier, why = 'maintain', f'{pm}+{wm} 落在可做格'
        elif act == 'reverse':
            tier, why = 'reverse', f'{pm}+{wm} 落在反手格'
        else:
            tier, why = 'drop', f'{pm}+{wm} 不在可做格'
    out = {'tier': tier, 'why': why}
    if buy_team:
        out['label'] = hint_label(tier, buy_team, other_team or '对手')
    return out

# ---------------------------------------------------------------- 展示用元数据

# 23 条各自 7 季（1920~2526）初盘结算统计：n 注 / 赢盘 / ROI / 过 50 季 / 最低季
RULE_STATS = {
   1: {'name': '主让0.25 受方低水≥0.25', 'n': 1444, 'wr': 56.13, 'roi': 0.52, 'pos': '7/7', 'low': 53.1},
   2: {'name': '主让0.25 让方低水≥0.25', 'n': 645, 'wr': 56.57, 'roi': 1.72, 'pos': '6/7', 'low': 48.2},
   3: {'name': '客让0.25 受方低水≥0.40', 'n': 90, 'wr': 57.53, 'roi': 0.22, 'pos': '5/7', 'low': 40.7},
   4: {'name': '客让0.25 让方低水0.15-0.30', 'n': 577, 'wr': 55.85, 'roi': 2.68, 'pos': '6/7', 'low': 48.1},
   5: {'name': '主让0.50 受方低水≥0.10', 'n': 1846, 'wr': 55.58, 'roi': 2.69, 'pos': '7/7', 'low': 51.6},
   6: {'name': '主让0.50 让方低水≥0.25', 'n': 191, 'wr': 58.12, 'roi': 4.61, 'pos': '7/7', 'low': 52.9},
   7: {'name': '客让0.50 受方低水≥0.15', 'n': 441, 'wr': 55.56, 'roi': 2.26, 'pos': '6/7', 'low': 40.9},
   8: {'name': '客让0.50 让方低水0.20-0.30', 'n': 138, 'wr': 57.25, 'roi': 4.94, 'pos': '5/7', 'low': 48.3},
   9: {'name': '主让0.75 受方低水0.20-0.25', 'n': 261, 'wr': 56.96, 'roi': 4.34, 'pos': '6/7', 'low': 45.0},
  10: {'name': '主让0.75 受方低水≥0.30', 'n': 82, 'wr': 56.12, 'roi': 0.10, 'pos': '6/6', 'low': 52.2},
  11: {'name': '主让0.75 让方低水0.15-0.25', 'n': 479, 'wr': 55.22, 'roi': 2.05, 'pos': '6/7', 'low': 46.9},
  12: {'name': '客让0.75 受方低水≥0.10', 'n': 372, 'wr': 55.10, 'roi': 2.00, 'pos': '5/7', 'low': 41.8},
  13: {'name': '客让0.75 让方低水0.10-0.20', 'n': 187, 'wr': 57.99, 'roi': 7.60, 'pos': '5/7', 'low': 44.3},
  14: {'name': '主让1.00 受方低水≥0.25', 'n': 322, 'wr': 56.45, 'roi': 1.11, 'pos': '5/7', 'low': 47.5},
  15: {'name': '主让1.00 让方低水0.10-0.15', 'n': 106, 'wr': 62.67, 'roi': 12.87, 'pos': '5/7', 'low': 40.0},
  16: {'name': '主让1.00 让方低水≥0.30', 'n': 86, 'wr': 55.71, 'roi': -0.37, 'pos': '5/6', 'low': 12.5},
  17: {'name': '客让1.00 受方低水≥0.10', 'n': 253, 'wr': 55.31, 'roi': 1.28, 'pos': '5/7', 'low': 41.9},
  18: {'name': '客让1.00 让方低水0.10-0.25', 'n': 150, 'wr': 56.07, 'roi': 3.29, 'pos': '6/7', 'low': 41.7},
  19: {'name': '客让1.25 受方低水0.10-0.20', 'n': 122, 'wr': 56.52, 'roi': 4.97, 'pos': '5/7', 'low': 25.0},
  20: {'name': '主让1.50 受方低水≥0.10', 'n': 366, 'wr': 56.28, 'roi': 4.03, 'pos': '6/7', 'low': 49.1},
  21: {'name': '客让1.50 受方低水≥0.20', 'n': 72, 'wr': 61.11, 'roi': 11.50, 'pos': '6/7', 'low': 33.3},
  22: {'name': '客让1.50 让方低水≥0.10', 'n': 93, 'wr': 61.29, 'roi': 13.31, 'pos': '6/7', 'low': 46.7},
  23: {'name': '主让1.75 受方低水0.10-0.40', 'n': 158, 'wr': 57.55, 'roi': 5.82, 'pos': '6/7', 'low': 50.0},
}

POOL_STATS = {'n': 8481, 'wr': 56.23, 'roi': 2.69, 'pos': '7/7', 'low': 53.6}
