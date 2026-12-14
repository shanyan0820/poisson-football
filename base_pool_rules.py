"""底池 v3 规则模块（初盘推荐 + 收盘档）

初盘：命中 11 个格子之一 -> 推荐，方向买低水方，结算按初盘盘口 + 初盘水位。

收盘：按收盘盘口 + 收盘水位结算（basis=close），全池一条规则，不看格、不看角色、
      不看盘口走向（升/降/翻/不动）：
        推荐方收盘水位 ≤0.85 且 收盘水差 ≥0.20 -> 可买 buy   2,197 注 56.19%、7/7、最低季 53.0
        其余                                  -> 观察 watch 7,029 注 49.89%、4/7、最低季 48.5
        反手买高水方 43.81%、0/7。
      逐格专属档、以及旧的“角色 × 盘口走向”四档已下线：收盘价结算下它们在格内
      无区分力，或只在某几格里凑巧过关，拼成组合即掉档。

格子编码：
  S<档><角色>  浅盘 0.25/0.50/0.75/1.00 × R=受让方低水 / G=让球方低水，水差 ≥0.20
               例外：0.75 只做受让方低水（S3G 已剔除：607 注 52.34%、4/7 季、最低季 43.5）
  D5R  1.25 受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
  D6R  1.50 主让、受方低水，水差 [0.25,0.40)
  D7R  1.75 主让、受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
  D8R  2.00+ 受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
"""
from __future__ import annotations

EPS = 1e-9
WATER_EPS = 0.005          # 水位“不动”容差（与盘口无关）

LEAGUE_ALLOWED = {'E0', 'E1', 'SP1', 'SP2', 'I1', 'I2', 'D1', 'D2',
                  'F1', 'F2', 'N1', 'P1', 'B1', 'SC0', 'G1'}   # 土超 T1 不进

# 七季 1920~2526 初盘结算统计（n 注 / 赢盘 / 过 50 季 / 最低季）
POOL_CELLS = {
    'S1R': {'name': '浅盘0.25 受方低水≥0.20', 'q': 1, 'role': 'recv', 'n': 3066, 'wr': 53.31, 'pos': '7/7', 'low': 50.9},
    'S1G': {'name': '浅盘0.25 让方低水≥0.20', 'q': 1, 'role': 'giver', 'n': 1607, 'wr': 54.10, 'pos': '7/7', 'low': 52.3},
    'S2R': {'name': '浅盘0.50 受方低水≥0.20', 'q': 2, 'role': 'recv', 'n': 1194, 'wr': 56.78, 'pos': '7/7', 'low': 52.1},
    'S2G': {'name': '浅盘0.50 让方低水≥0.20', 'q': 2, 'role': 'giver', 'n': 602, 'wr': 54.49, 'pos': '7/7', 'low': 50.5},
    'S3R': {'name': '浅盘0.75 受方低水≥0.20', 'q': 3, 'role': 'recv', 'n': 639, 'wr': 54.59, 'pos': '6/7', 'low': 48.8},
    'S4R': {'name': '浅盘1.00 受方低水≥0.20', 'q': 4, 'role': 'recv', 'n': 645, 'wr': 54.98, 'pos': '5/7', 'low': 46.5},
    'S4G': {'name': '浅盘1.00 让方低水≥0.20', 'q': 4, 'role': 'giver', 'n': 418, 'wr': 54.15, 'pos': '5/7', 'low': 43.5},
    'D5R': {'name': '深盘1.25 受方低水0.10-0.20/0.25-0.40', 'q': 5, 'role': 'recv', 'n': 500, 'wr': 53.83, 'pos': '6/7', 'low': 50.0},
    'D6R': {'name': '深盘1.50 主让 受方低水0.25-0.40', 'q': 6, 'role': 'recv', 'n': 88, 'wr': 56.82, 'pos': '4/7', 'low': 22.2},
    'D7R': {'name': '深盘1.75 主让 受方低水0.10-0.20/0.25-0.40', 'q': 7, 'role': 'recv', 'n': 121, 'wr': 57.82, 'pos': '5/7', 'low': 48.5},
    'D8R': {'name': '深盘2.00+ 受方低水0.10-0.20/0.25-0.40', 'q': 8, 'role': 'recv', 'n': 347, 'wr': 55.61, 'pos': '7/7', 'low': 51.9},
}
POOL_STATS = {'n': 9227, 'wr': 54.48, 'pos': '7/7', 'low': 53.0,
              'eff': 8041.5, 'net': 720.5}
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
        if q == 3 and is_giver:
            return None          # 0.75 让方低水已剔除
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


# ------------------------------------------------------------------ 收盘档（收盘价结算）

CLOSE_MAX_WATER = 0.85      # 低水方（推荐方）收盘水位上限
CLOSE_MIN_GAP = 0.20        # 收盘两边水位差下限

# 七季 1920~2526 底池内 9,226 注，按收盘盘口 + 收盘水位结算
CLOSE_TIERS = {
    'buy': {'name': '收盘可买', 'n': 2197, 'wr': 56.19, 'pos': '7/7', 'low': 53.0},
    'watch': {'name': '观察不下注', 'n': 7029, 'wr': 49.89, 'pos': '4/7', 'low': 48.5},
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


def close_tier(close_buy: float | None, close_other: float | None,
               role: str | None = None) -> tuple[str, str]:
    """收盘两档，按收盘盘口 + 收盘水位结算（七季 9,226 注底池内实测）：

    可买 buy   推荐方收盘水位 ≤0.85 且 收盘水差 ≥0.20
               2,197 注 56.19%、7/7 季过 50、最低季 53.0；反手买高水方 43.81%、0/7
    观察 watch 其余 7,029 注 49.89%、4/7 季、最低季 48.5（不下注）

    盘口走向（升/降/翻/不动）、角色、格号都不参与判定：这条规则横跨 11 格都成立，
    起作用的只有“收盘时水位被压得更低、而两边差距拉得更开”。水位倒挂直接落观察。
    role 仅为兼容旧签名保留，不参与判定。
    """
    if close_buy is None or close_other is None:
        return 'watch', '缺收盘水位，无法判定'
    cb, co = float(close_buy), float(close_other)
    if cb <= 0 or co <= 0:
        return 'watch', '收盘水位非法'
    if cb >= co - EPS:
        return 'watch', '收盘水位倒挂（推荐方已变高水）'
    gap = close_gap(cb, co)
    if cb <= CLOSE_MAX_WATER + EPS and gap >= CLOSE_MIN_GAP - EPS:
        return 'buy', f'收盘水位 {cb:.2f} ≤{CLOSE_MAX_WATER:.2f} 且水差 {gap:.2f} ≥{CLOSE_MIN_GAP:.2f}'
    if cb > CLOSE_MAX_WATER + EPS and gap < CLOSE_MIN_GAP - EPS:
        return 'watch', f'水位 {cb:.2f} 高于 {CLOSE_MAX_WATER:.2f}，水差 {gap:.2f} 也不足'
    if cb > CLOSE_MAX_WATER + EPS:
        return 'watch', f'水位 {cb:.2f} 高于 {CLOSE_MAX_WATER:.2f}'
    return 'watch', f'水差 {gap:.2f} 不足 {CLOSE_MIN_GAP:.2f}'


def close_hint(close_buy: float | None, close_other: float | None,
               buy_team: str | None = None,
               close_line: float | None = None,
               open_line: float | None = None,
               role: str | None = None) -> dict:
    """收盘提示：可买买（按收盘价结算）/ 观察不下注。"""
    tier, why = close_tier(close_buy, close_other, role)
    out = {'tier': tier, 'why': why, 'settle': CLOSE_BASIS,
           'close_line': close_line, 'close_buy': close_buy,
           'close_gap': (round(close_gap(close_buy, close_other), 2)
                         if close_buy is not None and close_other is not None else None)}
    if open_line is not None and close_line is not None:
        out['line_move'] = line_move(open_line, close_line)
    if tier == 'buy':
        out['label'] = f'收盘可买 {buy_team}' if buy_team else '收盘可买'
    else:
        out['label'] = f'观察 {buy_team}（不下注）' if buy_team else '观察不下注'
    return out
