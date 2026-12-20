"""底池 v4 规则模块（宽池初盘推荐 + 收盘水差判定）——2026-12-20 定稿

初盘：15 联赛、任意盘口，初盘水差 ≥0.20 即买低水方，按初盘盘口 + 初盘水位结算。
      只整档剔除 0.75 与 1.25（宽池+收盘水差口径下两档为负贡献）：
        0.75 档 212 注 49.18%、2/7 季、最低季 30.8（让方低水 45.25% 是主因）
        1.25 档  84 注 47.10%、2/7 季、最低季 28.6
      不再区分让球方/受让方低水，不再设深盘水差分带，不再限 1.75 必须主让。

收盘：按收盘盘口 + 收盘水位结算（basis=close），判定只看收盘水差：
      对方收盘水位 − 推荐方收盘水位 ≥ 0.20 -> 收盘可买；否则观察不下注。
      不看盘口走向、不逐格、不看水位高低，F0 平手盘同样适用。
      七季 1920~2526 实测（10,574 注底池内）：
        可买 2,728 注 56.07%、7/7 季过 50、最低季 53.3（2021/2122）
        观察 7,846 注 49.41%、2/7 季、最低季 47.9（24-25）
      留一季调参：七次训练均选中阈值 0.22，测试季平均 56.50%、最低 53.14；
      0.20 与 0.22 差距 0.3pp 以内，取 0.20 与初盘门槛同值。

格子编码（只按盘口绝对值分档，供展示与分档统计，不参与判定方向）：
  F0  平手盘        Q1  0.25        Q2  0.50
  Q4  1.00          Q6  1.50        Q7  1.75        D8  2.00 及以上
"""
from __future__ import annotations

EPS = 1e-9
WATER_EPS = 0.005          # 水位“不动”容差（与盘口无关）

LEAGUE_ALLOWED = {'E0', 'E1', 'SP1', 'SP2', 'I1', 'I2', 'D1', 'D2',
                  'F1', 'F2', 'N1', 'P1', 'B1', 'SC0', 'G1'}   # 土超 T1 不进

# 七季 1920~2526 初盘结算统计（n 注 / 赢盘 / 过 50 季 / 最低季），按盘口档
# 初盘统计只要求初盘字段；收盘统计另要求收盘水位有效，故底池 10,576 注中 10,574 注进收盘回放。
POOL_CELLS = {
    'F0': {'name': '平手盘 低水方 水差≥0.20', 'q': 0, 'role': 'recv', 'n': 2269, 'wr': 55.45, 'pos': '7/7', 'low': 54.2},
    'Q1': {'name': '0.25 低水方 水差≥0.20', 'q': 1, 'role': 'recv', 'n': 4673, 'wr': 53.58, 'pos': '7/7', 'low': 52.5},
    'Q2': {'name': '0.50 低水方 水差≥0.20', 'q': 2, 'role': 'recv', 'n': 1796, 'wr': 56.01, 'pos': '7/7', 'low': 52.7},
    'Q4': {'name': '1.00 低水方 水差≥0.20', 'q': 4, 'role': 'recv', 'n': 1063, 'wr': 54.65, 'pos': '6/7', 'low': 50.0},
    'Q6': {'name': '1.50 低水方 水差≥0.20', 'q': 6, 'role': 'recv', 'n': 364, 'wr': 55.77, 'pos': '6/7', 'low': 50.0},
    'Q7': {'name': '1.75 低水方 水差≥0.20', 'q': 7, 'role': 'recv', 'n': 138, 'wr': 53.72, 'pos': '5/7', 'low': 38.6},
    'D8': {'name': '2.00+ 低水方 水差≥0.20', 'q': 8, 'role': 'recv', 'n': 273, 'wr': 50.44, 'pos': '4/7', 'low': 42.5},
}
POOL_STATS = {'n': 10576, 'wr': 54.52, 'pos': '7/7', 'low': 53.1,
              'eff': 9587, 'net': 800.5}
POOL_CODES = tuple(POOL_CELLS)

SHALLOW_SP = 0.20           # 初盘水差下限（全盘口统一）
EXCLUDE_Q = (3, 5)          # 0.75 / 1.25 整档剔除


def cell_code(line: float, home_water: float, away_water: float) -> str | None:
    """宽池判定：初盘水差 ≥0.20 且盘口不在 0.75/1.25 两档 -> 返回盘口档编码。
    只看盘口绝对值与两边水位差，不区分让球方向；不入池返回 None。
    home_water / away_water 为香港水位（0.xx）。"""
    if line is None:
        return None
    if home_water is None or away_water is None:
        return None
    hw, aw = float(home_water), float(away_water)
    if hw <= 0 or aw <= 0:
        return None
    if abs(hw - aw) < SHALLOW_SP - WATER_EPS:
        return None
    a = abs(float(line))
    q = int(round(a / 0.25))
    if q in EXCLUDE_Q:
        return None
    if a < EPS:
        return 'F0'
    if q >= 8:
        return 'D8'
    return f'Q{q}'


def judge(league: str, line: float, home_odds: float, away_odds: float,
          rest_days: int | None = None) -> dict:
    """初盘判定。home_odds / away_odds 为十进制赔率（香港水位 + 1）。
    rest_days 仅为兼容旧签名，不参与判定。"""
    if league not in LEAGUE_ALLOWED:
        return {'status': 'league', 'code': None, 'side': None}
    if line is None:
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


# ------------------------------------------------------------------ 收盘档（收盘价结算）

CLOSE_LOW_MAX = 0.85        # 收盘水位分档：低水 ≤0.85
CLOSE_MID_MAX = 1.00        # 中水 <1.00；≥1.00 为高水
CLOSE_MOVE_MIN = 0.03       # 盘不动时水位变化 ≥0.03 才算升/降水

# 收盘档判定 = 收盘水差 ≥0.20 -> 收盘可买；未达 -> 观察不下注。
# 水差方向固定为「对方收盘水位 − 推荐方收盘水位」，推荐方必须仍是低水方。
# 不看盘口走向、不逐格、不看水位高低，F0 平手盘同样适用。
# 七季 1920~2526 宽池 10,574 注按收盘价结算：
#   可买 2,728 注 56.07%、7/7 季过 50、最低季 53.3；
#   观察 7,846 注 49.41%、2/7 季、最低季 47.9（24-25）。
CLOSE_MIN_GAP = 0.20
MOVE_CN = {'flat': '不动', 'up': '升盘', 'down': '降盘', 'flip': '翻盘'}
CLOSE_ALLOW_MOVES = ('flat', 'up', 'down', 'flip')

# 七季 1920~2526 宽池 10,574 注，按收盘盘口 + 收盘水位结算
CLOSE_TIERS = {
    'buy': {'name': '收盘可买', 'n': 2728, 'wr': 56.07, 'pos': '7/7', 'low': 53.3},
    'watch': {'name': '观察不下注', 'n': 7846, 'wr': 49.41, 'pos': '2/7', 'low': 47.9},
}
CLOSE_BASIS = 'close'


def line_move(open_line: float, close_line: float) -> str:
    """收盘盘口相对初盘的走向：flat 不变 / up 升盘（让球方让更多）/ down 降盘 / flip 翻盘。
    只用于展示“盘口怎么动”，不参与收盘档判定。"""
    if abs(close_line - open_line) < EPS:
        return 'flat'
    if open_line == 0 or close_line == 0:
        return 'down' if close_line == 0 or abs(close_line) < abs(open_line) else 'up'
    if (close_line > 0) != (open_line > 0) and abs(close_line) > EPS:
        return 'flip'
    return 'up' if abs(close_line) > abs(open_line) + EPS else 'down'


def close_gap(close_buy: float, close_other: float) -> float:
    """收盘两边水位差（香港水位绝对差）。"""
    return abs(float(close_buy) - float(close_other))


def close_water_level(close_buy: float) -> str:
    """收盘推荐方水位分档：低水 low / 中水 mid / 高水 high。"""
    cb = float(close_buy)
    if cb <= CLOSE_LOW_MAX + EPS:
        return 'low'
    if cb < CLOSE_MID_MAX - EPS:
        return 'mid'
    return 'high'


def close_state(move: str, open_buy: float | None, close_buy: float | None) -> str | None:
    """收盘状态（10 种）：不动·升水/降水/持平、升盘/降盘 × 低/中/高水、翻盘。

    move 来自 line_move（flat/up/down/flip）；不动档按推荐方水位变化分，
    升/降盘档按推荐方收盘水位水平分。
    """
    if close_buy is None:
        return None
    if move == 'flat':
        if open_buy is None:
            return '不动·持平'
        d = round(float(close_buy) - float(open_buy), 2)
        if d >= CLOSE_MOVE_MIN - EPS:
            return '不动·升水'
        if d <= -CLOSE_MOVE_MIN + EPS:
            return '不动·降水'
        return '不动·持平'
    if move == 'flip':
        return '翻盘'
    prefix = '升盘' if move == 'up' else '降盘'
    lvl_cn = {'low': '低水', 'mid': '中水', 'high': '高水'}[close_water_level(close_buy)]
    return f'{prefix}·{lvl_cn}'


def move_cn(move: str | None) -> str:
    """走向代码转中文：flat/up/down/flip -> 不动/升盘/降盘/翻盘。"""
    return MOVE_CN.get(move or '', move or '')


def close_tier_state(cell: str | None, move: str | None,
                     close_buy: float | None = None,
                     close_other: float | None = None) -> tuple[str, str]:
    """收盘两档：收盘水差 ≥0.20 即可买（不看格子、不看盘口走向）。

    close_buy / close_other 为推荐方与对方收盘水位（香港水位）。
    缺水位或推荐方已转为高水方（水差为负）一律观察。
    """
    if close_buy is None or close_other is None:
        return 'watch', '缺收盘水位，无法判定'
    gap = float(close_other) - float(close_buy)
    if gap >= CLOSE_MIN_GAP - WATER_EPS:
        return 'buy', f'收盘水差 {gap:.2f} ≥{CLOSE_MIN_GAP:.2f}'
    return 'watch', f'收盘水差 {gap:.2f} <{CLOSE_MIN_GAP:.2f}'


def close_hint(close_buy: float | None, close_other: float | None,
               buy_team: str | None = None,
               close_line: float | None = None,
               open_line: float | None = None,
               role: str | None = None,
               cell: str | None = None,
               open_buy: float | None = None) -> dict:
    """收盘提示：收盘水差 ≥0.20 -> 收盘可买（按收盘价结算），否则观察不下注。

    判定只看两边收盘水位差；state 里的盘口走向/水位细分仅用于页面展示。
    缺收盘水位一律按观察处理。
    """
    move = line_move(open_line, close_line) if (open_line is not None and close_line is not None) else None
    state = close_state(move, open_buy, close_buy) if move else None
    tier, why = close_tier_state(cell, move, close_buy, close_other)
    out = {'tier': tier, 'why': why, 'settle': CLOSE_BASIS,
           'close_line': close_line, 'close_buy': close_buy,
           'cell': cell, 'state': state,
           'close_gap': (round(close_gap(close_buy, close_other), 2)
                         if close_buy is not None and close_other is not None else None)}
    if move:
        out['line_move'] = move
    if tier == 'buy':
        out['label'] = f'收盘可买 {buy_team}' if buy_team else '收盘可买'
    else:
        out['label'] = f'观察 {buy_team}（不下注）' if buy_team else '观察不下注'
    return out
