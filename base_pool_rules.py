"""宽池初盘 v4 + 稳健双向收盘 + 盘口过滤（close-basis-v3-bidir25-linefilter）。

初盘：15 联赛、平手至 1.75 盘口，初盘水差 ≥0.20 即买低水方，按初盘盘口 + 初盘水位结算。
      整档剔除 0.75 与 1.25；2026-12-21 起再剔除 2.00 及以上全部深盘（原 D8 档，273 注）。

收盘：设 g = 对方收盘水位 − 初盘推荐方收盘水位。
      g ≥ +0.20：买初盘推荐方；g ≤ −0.25：改买收盘低水的对方；其余观察。
      反向只指水位高低反转，不要求盘口翻盘。
      同向与反向都按实际买入方向的收盘盘口 + 收盘水位结算（basis=close）。
      2026-12-21 起在“可买”之上再加盘口过滤（推荐方视角 dH = H收盘 − H初盘，
      H 为推荐方让球数：让球为负、受让为正；买入方 dH_buy 反向时取 −dH）：
        同向买入：dH < 0（推荐方盘口被推深）→ 放弃改观察；dH ≥ 0 → 保留；
        反向买入：dH < 0（推荐方盘口被推深 = 买入方盘口变浅）→ 保留；
                  dH ≥ 0（盘口不动或买入方盘口变深）→ 放弃改观察。
      七季 1920~2526 实测（剔除 2.00+ 后 10,301 注底池内的收盘可回测池）：
        过滤前 4,062 注 55.79%、最低季 52.8（同向 2,684 注 56.14；反向 1,378 注 55.10）；
        剔除 487 注坏格（同向且推荐方被推深 244 注 51.23%；反向且盘口不动 243 注 51.75%）
        后：同向 2,440 注 56.63%、7/7 季、最低 52.9；
            反向 1,132 注 55.78%、6/7 季、最低 50.0；
            合计 3,572 注 56.36%、ROI +1.65%、7/7 季过 50、最低季 54.4。
      留一季调参七次中六次选中反向阈值 0.25，一次选中 0.22，故采用稳健值 0.25。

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
POOL_STATS = {'n': 12251, 'wr': 54.32, 'pos': '—', 'low': None,
              'eff': None, 'net': None}
# 2027-01-01 起「盘口一刀不剔」，底池为 15 联赛任意盘口、初盘水差≥0.20 买低水方（七季 12,251 注 54.32%）。
# 原按盘口档的七季统计保留在下表，仅供展示，不参与判定。
for _q in (3, 5, 8, 9, 10, 11, 12, 13, 14, 15, 16):
    POOL_CELLS.setdefault(f'Q{_q}', {'name': f'{_q * 0.25:.2f} 低水方 水差≥0.20', 'q': _q,
                                     'role': 'recv', 'n': 0, 'wr': None, 'pos': '—', 'low': None})
POOL_CODES = tuple(POOL_CELLS)

# 线1（初盘线）七季 1920~2526：底池 + 买入方 ELO 比对手低 30 分以上，主客不限。
LINE1_ELO_MAX = -30.0
LINE1_STATS = {'n': 4032, 'eff': 3419.0, 'wr': 55.72, 'pos': '5/7', 'low': 52.5,
               'net': 391.0, 'water': 0.817, 'break': 55.04, 'roi': 1.04}

SHALLOW_SP = 0.20           # 初盘水差下限（全盘口统一）
EXCLUDE_Q = ()              # 2027-01-01 起盘口一刀不剔（原 0.75/1.25/2.00+ 剔除已撤销）
MAX_Q = 99                  # 上限放开：任意盘口都可以进池


def line_excluded(line: float) -> bool:
    """盘口是否落入剔除档。现行口径不剔任何盘口，恒为 False（保留函数供旧调用点使用）。"""
    if not EXCLUDE_Q and MAX_Q >= 99:
        return False
    a = abs(float(line))
    q = int(round(a / 0.25))
    return q in EXCLUDE_Q or q > MAX_Q


def cell_code(line: float, home_water: float, away_water: float) -> str | None:
    """宽池判定：初盘水差 ≥0.20 -> 返回盘口档编码（任意盘口，不剔档）。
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
    if line_excluded(float(line)):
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

# 收盘档：同向水差 ≥0.20 买原推荐方；水差 ≤−0.25 改买对方。
# g = 对方收盘水位 − 初盘推荐方收盘水位；中间区域观察不下注。
# 不看盘口走向、不逐格，F0 平手盘同样适用。
CLOSE_MIN_GAP = 0.20
CLOSE_REVERSE_MIN_GAP = 0.25
CLOSE_VERSION = 'close-basis-v4-away-gap20-elo30'

# 线2（收盘临场线）2027-01-01 上线：底池换成采集到的即时盘口——
#   收盘两边水位差 ≥0.20 且低水方必须是客队，且客队 ELO − 主队 ELO ≤ +30 → 买客队（收盘价结算）。
#   七季 4,278 注 55.68%、z+0.81、ROI+1.02%、5/7 季、最低季 54.5%。
CLOSE_AWAY_GAP_MIN = 0.20
CLOSE_AWAY_ELO_MAX = 30.0
MOVE_CN = {'flat': '不动', 'up': '升盘', 'down': '降盘', 'flip': '翻盘'}
CLOSE_ALLOW_MOVES = ('flat', 'up', 'down', 'flip')

# 七季 1920~2526 宽池（剔除 2.00+ 后 10,301 注），按实际收盘买入方向结算；
# 已叠加盘口过滤（v3）：观察档 6,729 注含原 g 观察 6,239 注 + 被盘口过滤 490 注。
CLOSE_TIERS = {
    'buy': {'name': '收盘可买', 'n': 3572, 'wr': 56.36, 'pos': '7/7', 'low': 54.4},
    'watch': {'name': '观察不下注', 'n': 6729, 'wr': 50.46, 'pos': '6/7', 'low': 49.2},
}
CLOSE_DIRECTIONS = {
    'same': {'name': '同向买入', 'n': 2440, 'wr': 56.63, 'pos': '7/7', 'low': 52.9},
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
    """稳健双向收盘：g≥+0.20 买原方向，g≤−0.25 改买对方，其余观察。

    close_buy / close_other 始终是初盘推荐方与对方收盘水位（香港水位）。
    本函数只做水差判定；盘口过滤在 close_hint 里按推荐方视角 dH 执行。缺水位一律观察。
    """
    if close_buy is None or close_other is None:
        return 'watch', '缺收盘水位，无法判定'
    gap = float(close_other) - float(close_buy)
    if gap >= CLOSE_MIN_GAP - WATER_EPS:
        return 'buy', f'同向收盘水差 {gap:.2f} ≥{CLOSE_MIN_GAP:.2f}'
    if gap <= -CLOSE_REVERSE_MIN_GAP + WATER_EPS:
        return 'buy', f'反向收盘水差 {gap:.2f} ≤-{CLOSE_REVERSE_MIN_GAP:.2f}，改买对方'
    return 'watch', f'收盘水差 {gap:.2f}，未达同向或反向门槛'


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
        direction = 'reverse' if signed_gap <= -CLOSE_REVERSE_MIN_GAP + WATER_EPS else 'same'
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


# ------------------------------------------------------------------ 线2：收盘临场线（客队低水）

# ---------------------------------------------------------------- 信心指数（信心档位）
# 口径：6 季 1920/2122/2223/2324/2425/2526（剔 2021 疫情季），线1 域 = 底池（初盘水差≥0.20 买低水方）
#       且买入方 ELO 比对手低 30 分以上；按「盘口结构 × 初盘水差」分四档，初盘锁定即可判定。
# 结构：半整球盘（平手/半球/一球/球半/两球…）；四分一盘（平半/半一/一球半/球半两…）。
# 两个维度是本批候选过滤里唯二有独立证据的（结构 7/7 季一致、水差平滑剂量反应），
# ELO 的细档（≤−40 / −40~−30）在 6 季里不单调、样本薄，故不再往下切。
CONFIDENCE_TIERS = {
    'A': {'label': '高', 'stars': 4, 'n': 479, 'wr': 63.66, 'low': 61.4, 'pos': '6/6',
          'rule': '半整球盘 × 初盘水差≥0.30'},
    'B': {'label': '中高', 'stars': 3, 'n': 1449, 'wr': 56.71, 'low': 49.5, 'pos': '5/6',
          'rule': '半整球盘 × 水差0.20~0.29；或 四分一盘 × 水差≥0.35'},
    'C': {'label': '中', 'stars': 2, 'n': 253, 'wr': 54.23, 'low': 44.8, 'pos': '3/6',
          'rule': '四分一盘 × 水差0.30~0.34'},
    'D': {'label': '低', 'stars': 1, 'n': 1144, 'wr': 52.97, 'low': 46.4, 'pos': '2/6',
          'rule': '四分一盘 × 水差0.20~0.29'},
}

# 线2（无初盘推荐、收盘即时选中的场次）只有收盘水差一个可用维度，证据弱于线1：
#   收盘客队低水 水差≥0.30 1,220 注 56.78%；水差 0.20~0.29 2,330 注 55.47%（6 季）。
CLOSE_CONFIDENCE_TIERS = {
    'B': {'label': '中高', 'stars': 3, 'n': 1220, 'wr': 56.78, 'pos': '—',
          'rule': '收盘客队低水 × 水差≥0.30'},
    'C': {'label': '中', 'stars': 2, 'n': 2330, 'wr': 55.47, 'pos': '—',
          'rule': '收盘客队低水 × 水差0.20~0.29'},
}
CONF_STRUCTURE_CN = {'H': '半整球盘', 'Q': '四分一盘'}


def board_structure(line: float | None) -> str | None:
    """盘口结构：H = 半整球盘（0/0.5/1.0/1.5/2.0…）；Q = 四分一盘（0.25/0.75/1.25/1.75…）。"""
    if line is None:
        return None
    q = round(abs(float(line)) * 4)
    return 'Q' if q % 2 == 1 else 'H'


def confidence_index(line: float | None, gap: float | None) -> dict | None:
    """线1 信心指数：只用初盘信息（盘口结构 + 初盘水差），返回档位与 6 季历史表现。"""
    if line is None or gap is None:
        return None
    st = board_structure(line)
    g = abs(float(gap))
    if st == 'H':
        tier = 'A' if g >= 0.30 - WATER_EPS else 'B'
    else:
        tier = 'B' if g >= 0.35 - WATER_EPS else ('C' if g >= 0.30 - WATER_EPS else 'D')
    out = dict(CONFIDENCE_TIERS[tier])
    out.update({'tier': tier, 'basis': 'open', 'structure': CONF_STRUCTURE_CN[st]})
    return out


def confidence_close(gap: float | None) -> dict | None:
    """线2 信心指数：只用收盘水差，返回档位与 6 季历史表现。"""
    if gap is None:
        return None
    tier = 'B' if abs(float(gap)) >= 0.30 - WATER_EPS else 'C'
    out = dict(CLOSE_CONFIDENCE_TIERS[tier])
    out.update({'tier': tier, 'basis': 'close'})
    return out


def close_away_verdict(home_water: float | None, away_water: float | None,
                       away_elo_diff: float | None) -> dict:
    """线2 判定：收盘（即时）两边水位差 ≥0.20 且低水方是客队，且客队 ELO − 主队 ELO ≤ +30。

    home_water / away_water 为同一时点采集到的买卖两边香港水位；
    away_elo_diff = 客队 ELO − 主队 ELO（缺失则一律观察，不猜）。
    返回 {'tier': 'buy'|'watch', 'side': 'away'|None, 'why', 'gap', 'label'}。
    """
    if home_water is None or away_water is None:
        return {'tier': 'watch', 'side': None, 'gap': None, 'label': '观察',
                'why': '缺即时水位，无法判定'}
    hw, aw = float(home_water), float(away_water)
    if hw <= 0 or aw <= 0:
        return {'tier': 'watch', 'side': None, 'gap': None, 'label': '观察',
                'why': '即时水位非法，无法判定'}
    gap = round(abs(hw - aw), 2)
    if not aw < hw - WATER_EPS:
        return {'tier': 'watch', 'side': None, 'gap': gap, 'label': '观察',
                'why': f'收盘低水方是主队（主{hw:.2f}/客{aw:.2f}），不买'}
    if gap < CLOSE_AWAY_GAP_MIN - WATER_EPS:
        return {'tier': 'watch', 'side': None, 'gap': gap, 'label': '观察',
                'why': f'收盘水差 {gap:.2f}，未达 {CLOSE_AWAY_GAP_MIN:.2f}'}
    if away_elo_diff is None:
        return {'tier': 'watch', 'side': None, 'gap': gap, 'label': '观察',
                'why': '缺 ELO 评分，无法判定'}
    if float(away_elo_diff) > CLOSE_AWAY_ELO_MAX + 1e-9:
        return {'tier': 'watch', 'side': None, 'gap': gap, 'label': '观察',
                'why': f'客队 ELO 差 {float(away_elo_diff):+.0f} > +{CLOSE_AWAY_ELO_MAX:.0f}'}
    return {'tier': 'buy', 'side': 'away', 'gap': gap, 'label': '可买',
            'why': (f'收盘客队低水 {aw:.2f} 对 {hw:.2f}（水差 {gap:.2f}），'
                    f'客队 ELO 差 {float(away_elo_diff):+.0f}')}

# ---------------- 信心档位 v5（2027-01-02：撤掉全池推荐，R4 池内分 3/4/5 星） ----------------
# 六季（1920/2122/2223/2324/2425/2526，剔 2021）全池 7164 场复算。
# 1) 全池只做底池过滤，R4 坏段一律不推荐（进观察），不再用「全池起 2 星」铺量：
#    命中任一块即 tier=0（观察、不下注、不进赛后统计）。
#      a. 买入方 ELO 差 ∈ [+20, +40)：676 场，收盘 45.66%（六季全部低于当季基准）
#      b. 两队 ELO 之和 ≥ 3100（强强对话）：969 场，收盘 47.96%（六季全部低于当季基准）
#      c. 买入方绝对 ELO ∈ [1500, 1560)：2279 场，收盘约 49%（六季五季低于基准）
#    三块并集 3125 场：收盘 48.96% / ROI −4.22%，初盘 52.37% / ROI −4.27%（两个口径都亏）。
# 2) 剩下 R4 池 4039 场：收盘 54.15% / ROI +4.11%，初盘 57.41% / ROI +3.49%。
#    池内按初盘水差 0.28 / 0.35 分 3 / 4 / 5 星（3 星就是 R4 池下限 0.20）：
#      3 星 [0.20,0.28)：2262 场，初盘 56.52%（ROI +3.20%）/ 收盘 53.80%（ROI +3.61%）
#      4 星 [0.28,0.35)：1124 场，初盘 57.62%（ROI +3.15%）/ 收盘 53.97%（ROI +3.81%）
#      5 星 ≥ 0.35     ： 653 场，初盘 60.28%（ROI +5.04%）/ 收盘 55.78%（ROI +6.37%）
#    4 星门槛取 0.28 而不是 0.30/0.35：0.26~0.28 是池内最弱的一段（557 场，收盘 52.18%），
#    卡在它上面才不会出现 4 星低于 3 星的倒挂（旧 0.30 门槛下 4 星 53.09% < 3 星 53.55%）。
#    5 星门槛取 0.35 而不是 0.36：0.35~0.36 这一段 97 场收盘 61.86%，是一年里最强的一小段。
# 诚实提示：3 星与 4 星区分度很弱（收盘差 0.17pp、初盘差 1.10pp，样本外顺序会翻转），
#    真正有区分度的只有 5 星（比 3 星高约 2pp）；分档只用于表述强弱，不作为收益预测。
# 两口径单调（收盘 53.80 < 53.97 < 55.78，初盘 56.52 < 57.62 < 60.28），逐季推荐合计
#    750/780/790/704/726/289 场，胜率 55.35/54.05/54.16/50.43/55.39/57.09。
TIER_ELO_LOW = -20.0        # v3 遗留门槛：2027-01-02 起彻底不参与筛选与分档，仅供旧口径复核
R4_ELO_REL_LO = 20.0        # R4 坏段 a：买入方 ELO 差下界（含）
R4_ELO_REL_HI = 40.0        #           上界（不含）
R4_ELO_SUM = 3100.0         # R4 坏段 b：两队 ELO 之和门槛（含）
R4_ELO_ABS_LO = 1500.0      # R4 坏段 c：买入方绝对 ELO 下界（含）
R4_ELO_ABS_HI = 1560.0      #           上界（不含）
TIER_GAP_2 = 0.20           # v4 遗留：2 星铺量档已取消，仅兼容引用
TIER_GAP_3 = 0.20           # 3 星：R4 池下限（初盘水差 ≥ 0.20）
TIER_GAP_4 = 0.28           # 4 星：R4 池内 ≥ 0.28
TIER_GAP_5 = 0.35           # 5 星：R4 池内 ≥ 0.35
TIER_ELO_DUAL = 30.0        # 仅留作兼容旧引用，v3 起不再使用双尾

# 六季复算实测（初盘价结算 / 收盘价结算），仅供审计，页面不展示
TIER_STATS = {
    5: {'stars': 5, 'n': 653, 'wr': 60.28, 'wr_close': 55.78, 'min_season': 49.69,
        'label': 'R4池 × 初盘水差≥0.35'},
    4: {'stars': 4, 'n': 1124, 'wr': 57.62, 'wr_close': 53.97, 'min_season': 45.80,
        'label': 'R4池 × 初盘水差 0.28~0.35'},
    3: {'stars': 3, 'n': 2262, 'wr': 56.52, 'wr_close': 53.80, 'min_season': 47.95,
        'label': 'R4池 × 初盘水差 0.20~0.28'},
    0: {'stars': 0, 'n': 3125, 'wr': 52.37, 'wr_close': 48.96, 'min_season': None,
        'label': 'R4 坏段（观察，不推荐、不进统计）'},
}

# 15 点档结算版本号：新记录一律用每日 15 点档采集价结算，旧记录仍挂 close-basis
INST_VERSION = 'inst15-basis-v1'


def giver_of(line: float | None) -> str | None:
    """按盘口符号定让球方：负盘主队让球、正盘客队让球；平手盘没有让球方（返回 None）。"""
    if line is None:
        return None
    v = float(line)
    if v < -WATER_EPS:
        return 'home'
    if v > WATER_EPS:
        return 'away'
    return None


def is_giver_low_water(line: float | None, side: str | None) -> bool:
    """低水方是不是让球方（热门）——现行口径这一类只进观察、不进推荐与统计。"""
    giver = giver_of(line)
    return giver is not None and side is not None and giver == side


def elo_low_ok(elo_buy, low: float | None = None) -> bool:
    """买入方 ELO 是否满足负尾门槛（≤ TIER_ELO_LOW，默认 −20）；缺失一律判不满足，不猜。"""
    if elo_buy is None or (isinstance(elo_buy, str) and not elo_buy.strip()):
        return False
    try:
        v = float(elo_buy)
    except (TypeError, ValueError):
        return False
    return v <= (TIER_ELO_LOW if low is None else float(low)) + 1e-9


def board_half(line: float | None) -> bool:
    """半/整球盘（0、0.5、1、1.5、2…）；四分一盘（0.25/0.75/1.25/1.75）返回 False。"""
    if line is None:
        return False
    return int(round(abs(float(line)) * 4)) % 2 == 0


def r4_blocked(elo_buy, elo_buy_abs, elo_sum) -> bool:
    """三块 ELO 坏段（R4）：命中任一块就停在 2 星、不升档。

    elo_buy     买入方 ELO − 对手 ELO（买入方视角，负数=买入方较弱）
    elo_buy_abs 买入方绝对 ELO
    elo_sum     两队绝对 ELO 之和
    任何一项缺失或不可解析一律按「命中」处理（不猜、不升档），避免缺数据时误升级。
    """
    try:
        rel = float(elo_buy)
        absb = float(elo_buy_abs)
        sm = float(elo_sum)
    except (TypeError, ValueError):
        return True
    if R4_ELO_REL_LO - 1e-9 <= rel < R4_ELO_REL_HI - 1e-9:
        return True
    if sm >= R4_ELO_SUM - 1e-9:
        return True
    return R4_ELO_ABS_LO - 1e-6 <= absb < R4_ELO_ABS_HI - 1e-6


def tier_of(line: float | None, gap_abs: float | None, elo_buy: float | None = None,
            elo_buy_abs: float | None = None, elo_sum: float | None = None) -> int:
    """返回信心星级 3~5；不入池或命中 R4 坏段返回 0（观察、不推荐）。

    gap_abs 为初盘两边水位差绝对值；elo_buy 为买入方 ELO − 对手 ELO；
    elo_buy_abs 为买入方绝对 ELO；elo_sum 为两队绝对 ELO 之和。
    v5（2027-01-02）：R4 池内才推荐——命中任一坏段直接 0；池内按初盘水差 0.20/0.28/0.35 分 3/4/5 星。
    """
    if line is None or gap_abs is None:
        return 0
    gap = float(gap_abs)
    if gap < TIER_GAP_3 - WATER_EPS:
        return 0
    if r4_blocked(elo_buy, elo_buy_abs, elo_sum):
        return 0
    if gap >= TIER_GAP_5 - 1e-9:
        return 5
    if gap >= TIER_GAP_4 - 1e-9:
        return 4
    return 3


def tier_meta(stars: int) -> dict:
    """给 feed / 页面用的档位元信息（只带星级与历史标签，页面只显示星级）。"""
    info = TIER_STATS.get(int(stars)) or {}
    return {'stars': int(stars), 'tier': 'T%d' % int(stars),
            'n': info.get('n'), 'wr': info.get('wr'), 'label': info.get('label')}

