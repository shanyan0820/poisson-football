"""宽池初盘 v4 + 稳健双向收盘 + 盘口过滤（close-basis-v4-abs88-bidir25-linefilter）。

初盘：15 联赛、平手至 1.75 盘口，初盘水差 ≥0.20 即买低水方，按初盘盘口 + 初盘水位结算。
      整档剔除 0.75 与 1.25；2026-12-21 起再剔除 2.00 及以上全部深盘（原 D8 档，273 注）。

收盘：初盘推荐方收盘水位 ≤ 0.88：买初盘推荐方；
      否则设 g = 对方收盘水位 − 初盘推荐方收盘水位，g ≤ −0.25：改买收盘低水的对方；
      其余观察（推荐方收盘水 >0.88 且水差未到反向门槛时不下注）。
      反向只指水位高低反转，不要求盘口翻盘。
      同向与反向都按实际买入方向的收盘盘口 + 收盘水位结算（basis=close）。
      2026-12-21 起在“可买”之上再加盘口过滤（推荐方视角 dH = H收盘 − H初盘，
      H 为推荐方让球数：让球为负、受让为正；买入方 dH_buy 反向时取 −dH）：
        同向买入：dH < 0（推荐方盘口被推深）→ 放弃改观察；dH ≥ 0 → 保留；
        反向买入：dH < 0（推荐方盘口被推深 = 买入方盘口变浅）→ 保留；
                  dH ≥ 0（盘口不动或买入方盘口变深）→ 放弃改观察。
      七季 1920~2526 实测（剔除 2.00+ 后 10,301 注底池内的收盘可回测池）：
        同向：推荐方收盘水位 ≤0.88 且 dH≥0，3,278 注 54.97%、7/7 季、最低 52.2；
        反向：g ≤−0.25 且 dH<0，1,132 注 55.78%、6/7 季、最低 50.0；
        可买合计 4,410 注 55.17%、ROI +0.37%、7/7 季过 50、最低季 52.0；
        观察 5,891 注 50.51%、4/7 季过 50、最低 49.1。
      反买不采用绝对水位阈值：单看推荐方收盘水 ≥0.95 的 3,269 注仅 52.07%、
      ROI −2.81%；现行 g ≤−0.25 的 1,132 注已全部满足推荐方收盘水 ≥0.95，
      因此反买保留水差门槛 0.25（实际反向买入方为收盘低水的对方）。

格子编码（只按盘口绝对值分档，供展示与分档统计，不参与判定方向）：
  F0  平手盘        Q1  0.25        Q2  0.50
  Q4  1.00          Q6  1.50        Q7  1.75
  2.00 及以上不入池（无编码）。
"""
from __future__ import annotations

EPS = 1e-9
WATER_EPS = 0.005          # 水位“不动”容差（与盘口无关）

LEAGUE_ALLOWED = {'E0', 'E1', 'SP1', 'SP2', 'I1', 'I2', 'D1', 'D2',
                  'F1', 'F2', 'N1', 'P1', 'B1', 'SC0', 'G1'}   # 土超 T1 不进

# 七季 1920~2526 初盘结算统计（n 注 / 赢盘 / 过 50 季 / 最低季），按盘口档
# 初盘统计只要求初盘字段；收盘统计另要求收盘水位有效，故底池 10,303 注中 10,301 注进收盘回放。
POOL_CELLS = {
    'F0': {'name': '平手盘 低水方 水差≥0.20', 'q': 0, 'role': 'recv', 'n': 2269, 'wr': 55.45, 'pos': '7/7', 'low': 54.2},
    'Q1': {'name': '0.25 低水方 水差≥0.20', 'q': 1, 'role': 'recv', 'n': 4673, 'wr': 53.58, 'pos': '7/7', 'low': 52.5},
    'Q2': {'name': '0.50 低水方 水差≥0.20', 'q': 2, 'role': 'recv', 'n': 1796, 'wr': 56.01, 'pos': '7/7', 'low': 52.7},
    'Q4': {'name': '1.00 低水方 水差≥0.20', 'q': 4, 'role': 'recv', 'n': 1063, 'wr': 54.65, 'pos': '6/7', 'low': 50.0},
    'Q6': {'name': '1.50 低水方 水差≥0.20', 'q': 6, 'role': 'recv', 'n': 364, 'wr': 55.77, 'pos': '6/7', 'low': 50.0},
    'Q7': {'name': '1.75 低水方 水差≥0.20', 'q': 7, 'role': 'recv', 'n': 138, 'wr': 53.72, 'pos': '5/7', 'low': 38.6},
}
POOL_STATS = {'n': 10303, 'wr': 54.62, 'pos': '7/7', 'low': 52.8,
              'eff': 9356, 'net': 798.5}
POOL_CODES = tuple(POOL_CELLS)

SHALLOW_SP = 0.20           # 初盘水差下限（全盘口统一）
EXCLUDE_Q = (3, 5)          # 0.75 / 1.25 整档剔除
MAX_Q = 7                   # 2.00 及以上（q≥8）整档剔除


def line_excluded(line: float) -> bool:
    """盘口是否落入剔除档：0.75 / 1.25 整档，以及 2.00 及以上全部深盘。"""
    a = abs(float(line))
    q = int(round(a / 0.25))
    return q in EXCLUDE_Q or q > MAX_Q


def cell_code(line: float, home_water: float, away_water: float) -> str | None:
    """宽池判定：初盘水差 ≥0.20 且盘口不在 0.75/1.25/2.00+ 剔除档 -> 返回盘口档编码。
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
    if q in EXCLUDE_Q or q > MAX_Q:
        return None
    if a < EPS:
        return 'F0'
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

# 收盘档：推荐方收盘水位 ≤0.88 买原推荐方；
# 否则 g = 对方收盘水位 − 初盘推荐方收盘水位 ≤−0.25 改买对方；其余观察。
# 不看盘口走向、不逐格，F0 平手盘同样适用。
CLOSE_SAME_MAX = 0.88
CLOSE_REVERSE_MIN_GAP = 0.25
CLOSE_VERSION = 'close-basis-v4-abs88-bidir25-linefilter'
MOVE_CN = {'flat': '不动', 'up': '升盘', 'down': '降盘', 'flip': '翻盘'}
CLOSE_ALLOW_MOVES = ('flat', 'up', 'down', 'flip')

# 七季 1920~2526 宽池（剔除 2.00+ 后 10,301 注），按实际收盘买入方向结算；
# 已叠加盘口过滤（v4 绝对水位同向 ≤0.88 + 反向水差 ≤−0.25）。
CLOSE_TIERS = {
    'buy': {'name': '收盘可买', 'n': 4410, 'wr': 55.17, 'pos': '7/7', 'low': 52.0},
    'watch': {'name': '观察不下注', 'n': 5891, 'wr': 50.51, 'pos': '4/7', 'low': 49.1},
}
CLOSE_DIRECTIONS = {
    'same': {'name': '同向买入', 'n': 3278, 'wr': 54.97, 'pos': '7/7', 'low': 52.2},
    'reverse': {'name': '反向买入', 'n': 1132, 'wr': 55.78, 'pos': '6/7', 'low': 50.0},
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


def rec_line_delta(open_line: float | None, close_line: float | None,
                   rec_side: str | None) -> float | None:
    """推荐方视角盘口变化 dH = H收盘 − H初盘。

    H 为推荐方让球数：推荐主队 H=主队盘口，推荐客队 H=−主队盘口（让球为负、受让为正）。
    dH<0 表示推荐方让得更多/受让更少（对推荐方不利，即“盘口被推深”）；
    dH>0 表示盘口对推荐方变浅。缺盘口或缺推荐方向返回 None。
    """
    if open_line is None or close_line is None or rec_side not in ('home', 'away'):
        return None
    o, c = float(open_line), float(close_line)
    if rec_side == 'away':
        o, c = -o, -c
    d = round(c - o, 4)
    return 0.0 if abs(d) < EPS else d


def close_tier_state(cell: str | None, move: str | None,
                     close_buy: float | None = None,
                     close_other: float | None = None) -> tuple[str, str]:
    """稳健双向收盘：推荐方收盘水≤0.88 买原方向，否则水差≤−0.25 改买对方，其余观察。

    close_buy / close_other 始终是初盘推荐方与对方收盘水位（香港水位）。
    本函数只做水位判定；盘口过滤在 close_hint 里按推荐方视角 dH 执行。缺水位一律观察。
    """
    if close_buy is None or close_other is None:
        return 'watch', '缺收盘水位，无法判定'
    cb, co = float(close_buy), float(close_other)
    if cb <= CLOSE_SAME_MAX + WATER_EPS:
        return 'buy', f'推荐方收盘水位 {cb:.2f} ≤{CLOSE_SAME_MAX:.2f}，同向买入'
    gap = co - cb
    if gap <= -CLOSE_REVERSE_MIN_GAP + WATER_EPS:
        return 'buy', f'反向收盘水差 {gap:.2f} ≤-{CLOSE_REVERSE_MIN_GAP:.2f}，改买对方'
    return 'watch', f'推荐方收盘水位 {cb:.2f}、收盘水差 {gap:.2f}，未达同向或反向门槛'


def close_hint(close_buy: float | None, close_other: float | None,
               buy_team: str | None = None,
               close_line: float | None = None,
               open_line: float | None = None,
               role: str | None = None,
               cell: str | None = None,
               open_buy: float | None = None,
               other_team: str | None = None,
               rec_side: str | None = None) -> dict:
    """返回收盘档位、实际买入相对方向与提示文案。

    direction=same 表示买初盘推荐方，reverse 表示改买对方，None 表示观察。
    close_buy / close_other 仍按初盘推荐方/对方传入，不因反向而交换。
    rec_side 为初盘推荐方（'home'/'away'）；给出后按推荐方视角 dH 做盘口过滤：
      同向买入且 dH<0（推荐方盘口被推深）→ 观察；
      反向买入且 dH≥0（盘口不动或买入方盘口变深）→ 观察。
    缺 rec_side 或盘口时不做盘口过滤，仅按水差判定。
    """
    move = line_move(open_line, close_line) if (open_line is not None and close_line is not None) else None
    state = close_state(move, open_buy, close_buy) if move else None
    tier, why = close_tier_state(cell, move, close_buy, close_other)
    signed_gap = (float(close_other) - float(close_buy)
                  if close_buy is not None and close_other is not None else None)
    direction = None
    if tier == 'buy':
        same_by_level = (close_buy is not None
                         and float(close_buy) <= CLOSE_SAME_MAX + WATER_EPS)
        direction = 'same' if same_by_level else 'reverse'
    dH = rec_line_delta(open_line, close_line, rec_side) if direction else None
    if tier == 'buy' and dH is not None:
        if direction == 'same' and dH < -EPS:
            tier, direction = 'watch', None
            why = f'同向买入但推荐方盘口被推深（dH {dH:+.2f}），放弃'
        elif direction == 'reverse' and dH >= -EPS:
            tier, direction = 'watch', None
            if abs(dH) <= EPS:
                why = '反向买入但盘口未动（dH +0.00），放弃'
            else:
                why = f'反向买入但推荐方盘口变浅（dH {dH:+.2f}，买入方盘口未变浅），放弃'
    out = {'tier': tier, 'why': why, 'settle': CLOSE_BASIS,
           'close_line': close_line, 'close_buy': close_buy,
           'cell': cell, 'state': state, 'direction': direction,
           'line_dH': dH,
           'signed_gap': round(signed_gap, 2) if signed_gap is not None else None,
           'close_gap': (round(close_gap(close_buy, close_other), 2)
                         if close_buy is not None and close_other is not None else None)}
    if move:
        out['line_move'] = move
    selected_team = other_team if direction == 'reverse' else buy_team
    if tier == 'buy':
        out['label'] = f'收盘可买 {selected_team}' if selected_team else '收盘可买'
    else:
        out['label'] = f'观察 {buy_team}（不下注）' if buy_team else '观察不下注'
    return out
