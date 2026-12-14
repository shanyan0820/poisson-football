"""底池 v3 规则模块（初盘推荐 + 收盘提示）

初盘：命中 12 个格子之一 -> 推荐，方向买低水方，结算按初盘盘口 + 初盘水位。
收盘：只做临场提示，不改结算。按七季 9,833 场收盘结算统计，唯一稳定可用格是
      「收盘盘口不动 + 我方水位降 ≥0.02」，500 注 56.55%、7/7 季过 50、最低季 52.4；
      其余状态（盘口升/降、水位升/平）收盘结算全在 47~51%，一律提示放弃；
      反手没有可做格（最高反手格 51.95% 且只 2/7 季过 50），不输出反手。

格子编码：
  S<档><角色>  浅盘 0.25/0.50/0.75/1.00 × R=受让方低水 / G=让球方低水，水差 ≥0.20
  D5R  1.25 受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
  D6R  1.50 主让、受方低水，水差 [0.25,0.40)
  D7R  1.75 主让、受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
  D8R  2.00+ 受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
"""
from __future__ import annotations

EPS = 1e-9
WATER_EPS = 0.005          # 水位“不动”容差（与盘口无关）
CLOSE_RISE_MAX = 0.02      # 允许的升水上限：我方水位升不超过 0.02 仍算“没有明显升水”

LEAGUE_ALLOWED = {'E0', 'E1', 'SP1', 'SP2', 'I1', 'I2', 'D1', 'D2',
                  'F1', 'F2', 'N1', 'P1', 'B1', 'SC0', 'G1'}   # 土超 T1 不进

# 七季 1920~2526 初盘结算统计（n 注 / 赢盘 / 过 50 季 / 最低季）
POOL_CELLS = {
    'S1R': {'name': '浅盘0.25 受方低水≥0.20', 'q': 1, 'role': 'recv', 'n': 3066, 'wr': 53.31, 'pos': '7/7', 'low': 50.9},
    'S1G': {'name': '浅盘0.25 让方低水≥0.20', 'q': 1, 'role': 'giver', 'n': 1607, 'wr': 54.10, 'pos': '7/7', 'low': 52.3},
    'S2R': {'name': '浅盘0.50 受方低水≥0.20', 'q': 2, 'role': 'recv', 'n': 1194, 'wr': 56.78, 'pos': '7/7', 'low': 52.1},
    'S2G': {'name': '浅盘0.50 让方低水≥0.20', 'q': 2, 'role': 'giver', 'n': 602, 'wr': 54.49, 'pos': '7/7', 'low': 50.5},
    'S3R': {'name': '浅盘0.75 受方低水≥0.20', 'q': 3, 'role': 'recv', 'n': 639, 'wr': 54.59, 'pos': '6/7', 'low': 48.8},
    'S3G': {'name': '浅盘0.75 让方低水≥0.20', 'q': 3, 'role': 'giver', 'n': 607, 'wr': 52.34, 'pos': '4/7', 'low': 43.5},
    'S4R': {'name': '浅盘1.00 受方低水≥0.20', 'q': 4, 'role': 'recv', 'n': 645, 'wr': 54.98, 'pos': '5/7', 'low': 46.5},
    'S4G': {'name': '浅盘1.00 让方低水≥0.20', 'q': 4, 'role': 'giver', 'n': 418, 'wr': 54.15, 'pos': '5/7', 'low': 43.5},
    'D5R': {'name': '深盘1.25 受方低水0.10-0.20/0.25-0.40', 'q': 5, 'role': 'recv', 'n': 500, 'wr': 53.83, 'pos': '6/7', 'low': 50.0},
    'D6R': {'name': '深盘1.50 主让 受方低水0.25-0.40', 'q': 6, 'role': 'recv', 'n': 88, 'wr': 56.82, 'pos': '4/7', 'low': 22.2},
    'D7R': {'name': '深盘1.75 主让 受方低水0.10-0.20/0.25-0.40', 'q': 7, 'role': 'recv', 'n': 121, 'wr': 57.82, 'pos': '5/7', 'low': 48.5},
    'D8R': {'name': '深盘2.00+ 受方低水0.10-0.20/0.25-0.40', 'q': 8, 'role': 'recv', 'n': 347, 'wr': 55.61, 'pos': '7/7', 'low': 51.9},
}
POOL_STATS = {'n': 9834, 'wr': 54.35, 'pos': '7/7', 'low': 53.2}
POOL_CODES = tuple(POOL_CELLS)

SHALLOW_SP = 0.20
DEEP_BANDS = ((0.10, 0.20), (0.25, 0.40))


def _in_band(sp: float) -> bool:
    return any(lo - EPS <= sp < hi - EPS for lo, hi in DEEP_BANDS)


def cell_code(line: float, home_water: float, away_water: float) -> str | None:
    """按初盘盘口 + 水位判定落在哪个格子；不入池返回 None。
    home_water / away_water 为香港水位（0.xx）。"""
    if line in (None, 0) or abs(line) < EPS:
        return None
    if home_water is None or away_water is None:
        return None
    hw, aw = float(home_water), float(away_water)
    if hw <= 0 or aw <= 0 or abs(hw - aw) < EPS:
        return None
    q = min(int(round(abs(line) / 0.25)), 8)
    sp = abs(hw - aw)
    low_home = hw < aw
    is_giver = low_home == (line < 0)
    home_gives = line < 0
    if q <= 4:
        if sp < SHALLOW_SP - EPS:
            return None
        return f'S{q}{"G" if is_giver else "R"}'
    if is_giver:
        return None
    if q == 5:
        return 'D5R' if _in_band(sp) else None
    if q == 6:
        return 'D6R' if (home_gives and 0.25 - EPS <= sp < 0.40 - EPS) else None
    if q == 7:
        return 'D7R' if (home_gives and _in_band(sp)) else None
    return 'D8R' if _in_band(sp) else None


def judge(league: str, line: float, home_odds: float, away_odds: float,
          rest_days: int | None = None) -> dict:
    """初盘判定。home_odds / away_odds 为十进制赔率（香港水位 + 1）。
    rest_days 仅为兼容旧签名，不参与判定。"""
    if league not in LEAGUE_ALLOWED:
        return {'status': 'league', 'code': None, 'side': None}
    if line is None or abs(line) < EPS:
        return {'status': 'no_line', 'code': None, 'side': None}
    if home_odds is None or away_odds is None:
        return {'status': 'no_odds', 'code': None, 'side': None}
    hw, aw = home_odds - 1.0, away_odds - 1.0
    code = cell_code(line, hw, aw)
    if code is None:
        return {'status': 'no_rule', 'code': None, 'side': None}
    side = 'home' if hw < aw - EPS else 'away'
    return {'status': 'ok', 'code': code, 'side': side, 'line': line,
            'buy_water': hw if side == 'home' else aw,
            'other_water': aw if side == 'home' else hw,
            'spread': abs(hw - aw)}


# ------------------------------------------------------------------ 收盘提示


def line_move(open_line: float, close_line: float) -> str:
    """收盘盘口相对初盘的走向：flat 不变 / up 升盘（让球方让更多）/ down 降盘 / flip 翻盘。"""
    if abs(close_line - open_line) < EPS:
        return 'flat'
    if open_line == 0 or close_line == 0:
        return 'down' if close_line == 0 or abs(close_line) < abs(open_line) else 'up'
    if (close_line > 0) != (open_line > 0) and abs(close_line) > EPS:
        return 'flip'
    return 'up' if abs(close_line) > abs(open_line) + EPS else 'down'


CLOSE_TIERS = {
    'strong': {'name': '信号强', 'n': 1681, 'wr': 54.35, 'pos': '7/7', 'low': 51.7},
    'weak': {'name': '信号弱', 'n': 6115, 'wr': 51.08, 'pos': '5/7', 'low': 49.2},
    'reverse': {'name': '反买', 'n': 1417, 'wr': 52.08, 'pos': '5/7', 'low': 47.3},
    'drop': {'name': '放弃', 'n': 620, 'wr': None, 'pos': None, 'low': None},
}


def close_tier(open_line: float, close_line: float, open_buy: float,
               close_buy: float, role: str | None = None) -> tuple[str, str]:
    """收盘四档（七季 9,833 注收盘结算统计）：

    强档 strong  盘口不动 + 我方升幅 ≤0.02（持平或降水）1,681 注 54.35%、7/7、最低 51.7
    弱档 weak    盘口不动 + 我方升水 >0.02（3,774 注 51.45%、6/7、49.9）
                 + 降盘 + 我方升水（仅受方低水 2,341 注 50.41%、5/7、46.1）
                 合并 6,115 注 51.08%、5/7、最低季 49.2
    反买 reverse 升盘 + 我方升水 + 让球方低水 1,417 注 52.08%、5/7、最低 47.3，买对手
    放弃 drop    其余 620 注（升盘不升水、降盘不升水、翻盘、反买里的受方低水）
    """
    move = line_move(open_line, close_line)
    rise = close_buy - open_buy
    if move == 'flat':
        if rise <= CLOSE_RISE_MAX + EPS:
            return 'strong', '盘口不动 + 我方水位未明显升'
        return 'weak', '盘口不动 + 我方升水'
    if move == 'down' and rise > CLOSE_RISE_MAX + EPS:
        if role == 'recv':
            return 'weak', '降盘 + 我方升水'
        return 'drop', '降盘升水但为让方低水（53 注样本不足）'
    if move == 'up' and rise > CLOSE_RISE_MAX + EPS:
        if role == 'giver':
            return 'reverse', '升盘 + 我方升水（让方低水），反手买对手'
        return 'drop', '升盘升水但为受方低水（177 注 4/7 季，不做）'
    if move == 'flip':
        return 'drop', '盘口翻盘'
    return 'drop', '盘口动了但水位没升'


def close_hint(open_line: float, close_line: float,
               open_buy: float, close_buy: float,
               buy_team: str | None = None,
               other_team: str | None = None,
               role: str | None = None) -> dict:
    """临场提示：信号强维持 / 信号弱维持 / 反买对手 / 放弃（只作预警，不参与结算）。"""
    tier, why = close_tier(open_line, close_line, open_buy, close_buy, role)
    out = {'tier': tier, 'why': why, 'line_move': line_move(open_line, close_line),
           'water_rise': round(close_buy - open_buy, 3)}
    if tier == 'reverse':
        out['side'] = 'other'
        out['label'] = f'反买 {other_team}' if other_team else '反买'
    elif tier == 'strong':
        out['label'] = f'信号强 维持 {buy_team}' if buy_team else '信号强'
    elif tier == 'weak':
        out['label'] = f'信号弱 维持 {buy_team}' if buy_team else '信号弱'
    else:
        out['label'] = '放弃'
    return out
