"""底池 v3 规则模块（初盘推荐 + 收盘档）

初盘：命中 11 个格子之一 -> 推荐，方向买低水方，结算按初盘盘口 + 初盘水位。

收盘：按收盘盘口 + 收盘水位结算（basis=close），判定用「格 × 收盘状态」白名单：
      收盘状态 = 盘口走向（不动 / 升盘 / 降盘 / 翻盘）+ 水位变化与水位档，共 10 种；
      白名单 CLOSE_ALLOW 逐格列出可买的收盘走向，命中即 buy，未命中一律 watch（不下注）。
      白名单来源（2026-12-20 定稿）：只分 4 种收盘走向（不动 / 升盘 / 降盘 / 翻盘），
      每格把赢盘率 <50% 的走向剔掉、≥50% 的全留；不看水位细分，也不另设样本量门槛。
        命中 6,938 注 52.82%、7/7 季过 50、最低季 51.5（2021-22）
        未命中 2,288 注 46.71%、0/7 季、最低季 44.1（24-25）

格子编码：
  S<档><角色>  浅盘 0.25/0.50/0.75/1.00 × R=受让方低水 / G=让球方低水，水差 ≥0.20
               例外：0.75 只做受让方低水（S3G 已剔除：607 注 52.34%、4/7 季、最低季 43.5）
  D5R  1.25 受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
  D6R  1.50 主让、受方低水，水差 [0.25,0.40)
  D7R  1.75 主让、受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
  D8R  2.00+ 受方低水，水差 [0.10,0.20) ∪ [0.25,0.40)
  F0   平手盘（AH=0），买低水方，初盘水差 ≥0.20
       七季 2,269 注 55.45%、7/7 季、最低季 54.2
       收盘档白名单未定（平手盘收盘四态待回测），收盘一律显示不下注。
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
    'F0': {'name': '平手盘 低水方 水差≥0.20', 'q': 0, 'role': 'recv', 'n': 2269, 'wr': 55.45, 'pos': '7/7', 'low': 54.2},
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
    if line is None:
        return None
    if home_water is None or away_water is None:
        return None
    hw, aw = float(home_water), float(away_water)
    if hw <= 0 or aw <= 0 or abs(hw - aw) < EPS:
        return None
    if abs(line) < EPS:                      # 平手盘：只看水差，不看让球方向
        return 'F0' if abs(hw - aw) >= SHALLOW_SP - EPS else None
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

# 收盘档判定 = 格 × 收盘走向命中白名单 -> 收盘可买；未命中 -> 观察不下注。
# 只按 4 种收盘走向判定（不动/升盘/降盘/翻盘），水位只用于页面展示，不参与判定。
# 七季 1516~2526 底池内 9,226 注按收盘价结算：
#   可买 6,938 注 52.82%、7/7 季过 50、最低季 51.5（2021-22）；
#   观察 2,288 注 46.71%、0/7 季、最低季 44.1（24-25）。
CLOSE_ALLOW = {
    'S1R': ('flat', 'up', 'flip'),
    'S1G': ('flat', 'down', 'flip'),
    'S2R': ('flat', 'down'),
    'S2G': ('flat', 'up'),
    'S3R': ('flat', 'down'),
    'S4R': ('flat', 'down'),
    'S4G': ('flat', 'down'),
    'D5R': ('flat', 'up'),
    'D6R': ('up', 'down'),
    'D7R': ('flat', 'up'),
    'D8R': ('flat', 'up', 'down'),
    'F0': (),        # 平手盘收盘档：四态回测无一过关（全部 50.86%、0/7 季），一律不下注
}
MOVE_CN = {'flat': '不动', 'up': '升盘', 'down': '降盘', 'flip': '翻盘'}
CLOSE_ALLOW_MOVES = ('flat', 'up', 'down', 'flip')

# 七季 1516~2526 底池内 9,226 注，按收盘盘口 + 收盘水位结算（只看白名单，不套水位门槛）
CLOSE_TIERS = {
    'buy': {'name': '收盘可买', 'n': 6938, 'wr': 52.82, 'pos': '7/7', 'low': 51.5},
    'watch': {'name': '观察不下注', 'n': 2288, 'wr': 46.71, 'pos': '0/7', 'low': 44.1},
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


def close_tier_state(cell: str | None, move: str | None) -> tuple[str, str]:
    """收盘两档（白名单口径）：格 + 收盘走向（flat/up/down/flip）命中即可买。

    七季 9,226 注实测：命中 6,938 注 52.82%、7/7 季过 50、最低季 51.5；
    未命中 2,288 注为观察档（不下注，46.71%、0/7 季、最低季 44.1）。
    """
    if not move:
        return 'watch', '缺收盘盘口走向，无法判定'
    if cell == 'F0':
        return 'watch', '平手盘收盘档不开（四态回测无一过关）'
    if not cell:
        return 'watch', '未识别格子，按观察处理'
    allowed = CLOSE_ALLOW.get(cell) or ()
    if move in allowed:
        return 'buy', f'{cell} 收盘{move_cn(move)}在白名单内'
    return 'watch', f'{cell} 收盘{move_cn(move)}不在白名单'


def close_hint(close_buy: float | None, close_other: float | None,
               buy_team: str | None = None,
               close_line: float | None = None,
               open_line: float | None = None,
               role: str | None = None,
               cell: str | None = None,
               open_buy: float | None = None) -> dict:
    """收盘提示：格 × 收盘走向命中白名单 -> 收盘可买（按收盘价结算），否则观察不下注。

    判定只看走向；state 里的水位细分仅用于页面展示。格子或走向缺失一律按观察处理。
    """
    move = line_move(open_line, close_line) if (open_line is not None and close_line is not None) else None
    state = None
    if move and cell and close_buy is not None:
        # 唯一判定：格 × 收盘走向白名单。格子缺失时一律按观察处理（不放行）。
        state = close_state(move, open_buy, close_buy)
        tier, why = close_tier_state(cell, move)
    else:
        tier, why = 'watch', '缺盘口走向或格子，无法判定'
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
