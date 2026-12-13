"""亚盘初盘水位差规则（五步法）—— 站点推荐引擎

替代原有 38 条融合 / 15 条精确线 / S-A-B-C 分级体系，唯一推荐来源。

口径（与《上线锁定》《上线验收》完全一致）：
    步1 只做让球盘（盘口 != 0），平手盘不做
    步2 水位 = 十进制赔率 - 1；水位差 = 让球方水位 - 受让方水位（带符号）
    步3 0.20 <= |水位差| <= 0.45
    步4 盘口须在主让/客让各自的白名单档位内（见 _ALLOWED_Q）
        例外：0.25 档（主让、客让都做）方向固定买受让方，不看水位高低，
              属"临场确认型"规则——开球前约 1 小时盘口与初盘一致才买，
              升盘 / 降盘 / 翻向一律放弃；赛后统计只计入盘口未动的场次
    其余档位仍按"买水位低的一方"
    步5 下注方上一场联赛距今 <= 3 天 -> 不做

三条铁律：
    1. 上层只决定做不做，绝不改方向
    2. 只用初盘（平博单家），不用即时盘
    3. 赢盘率必须扣走盘：(全赢 + 赢半/2) / (全赢 + 赢半/2 + 全输 + 输半/2)

成绩（15 联赛 · 7 季 · 平博初盘 · 扣走盘）：
    现行五步  7,616 场  54.61%  七季 7/7  最低季 51.88%（有效 6,692 场，净 +616.5）
    0.25 起   4,318 场  56.25%  七季 7/7  最低季 53.35%
    0.30 起   2,102 场  57.54%  七季 7/7  最低季 53.50%

土超（T1）观察不推：照常采集，不出方向。
"""
from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------- 冻结参数

LO = 0.20                 # 底座下限（改这里即全局生效）
HI = 0.45                 # 底座上限（2026-12-09 复核后由 0.40 上调）
EPS = 1e-9                # 浮点容差：大量场次水位差恰为 0.20，实为 0.19999999999999998
REST_MAX = 3              # 下注方休息 <= 3 天不做

# 观察不推：照常采集与展示，但不输出方向
WATCH_ONLY = {'T1': '土超'}

# 结构档配额：观察联赛里只开"主让 0.5 + 客队低水 + 水位差 0.20~0.45"这一格，
# 不开整个联赛。依据：15 联赛该格 831 注 58.36%/+6.24%；土超该格 45 注
# 55.56%/+0.82%，逐季 60/85.7/14.3/40/50/53.8/100% 波动极大。
STRUCTURE_QUOTA = {'T1': '土超'}
STRUCTURE_LINE = -0.50            # 主让半球（主队视角 line<0 即主让）

# 允许出推荐的联赛（15 个）。不在此表内一律不出方向。
LEAGUES = {
    'E0': '英超', 'E1': '英冠',
    'SP1': '西甲', 'SP2': '西乙',
    'I1': '意甲', 'I2': '意乙',
    'D1': '德甲', 'D2': '德乙',
    'F1': '法甲', 'F2': '法乙',
    'N1': '荷甲', 'P1': '葡超',
    'B1': '比甲', 'SC0': '苏超', 'G1': '希腊超',
}

STAGE_TEXT = {
    'ok': '满足五步条件',
    'no_line': '平手盘，不做',
    'no_odds': '无平博初盘，不做',
    'out_of_band': f'水位差不在 {LO:.2f}~{HI:.2f}，不做',
    'line_branch': '盘口分支不符，不做',
    'rest': f'下注方休息 ≤{REST_MAX} 天，不做',
    'watch_only': '观察联赛，不出方向',
    'league': '不在推荐联赛范围',
}


# ---------------------------------------------------------------- 核心判定

def water(hk_odds: float) -> float:
    """十进制赔率 -> 香港盘水位"""
    return float(hk_odds) - 1.0


def is_structure(line: float, home_odds: float, away_odds: float) -> bool:
    """结构档：主让 0.50 + 客队低水 + |水位差| 落在 LO~HI（只认初盘口径）。"""
    try:
        hw, aw = water(home_odds), water(away_odds)
    except (TypeError, ValueError):
        return False
    if hw <= 0 or aw <= 0:
        return False
    if abs(line - STRUCTURE_LINE) > EPS:
        return False
    if not (aw < hw - EPS):        # 客队必须低水
        return False
    return LO - EPS <= abs(hw - aw) <= HI + EPS


def spread(line: float, home_water: float, away_water: float) -> float:
    """水位差 = 让球方水位 - 受让方水位

    line < 0 主队让球，line > 0 客队让球。
    负值 -> 让球方水位更低 -> 买让球方；正值 -> 受让方更低 -> 买受让方。
    """
    hf = line < 0
    fav = home_water if hf else away_water
    dog = away_water if hf else home_water
    return round(fav - dog, 4)


# 步4 盘口白名单（2026-12-09 三次复核：只剔逐季不稳的最差档，其余放回）
#   主让：0.25 2,783场/54.6%、0.50 1,267/56.4%、0.75 857/54.4%、1.00 706/53.1%、
#         1.25 289/54.6%、1.75 101/56.8%、2.00 124/53.8%
#   客让：0.50 376/55.1%、1.00 269/57.7%、1.50 98/63.3%
#   剔除：主让 1.5(232场/51.3%，7 季仅 3 季过 50)、2.25/2.5/≥2.75（样本<80 或太差）；
#         客让 0.25(53.5%，原本即剔)、0.75(271场/52.0%)、1.25(97场/45.1%)、≥1.75（样本不足）
# 以"四分之一球"为单位存盘口档位，避免浮点比较误差。
# 2026-12-13：0.25 档改为"买受让方"（临场确认型规则），主让/客让两侧同时放行。
#   主让 0.25 买客队 3,070注 55.74%、7/7 季>50；不动子集 1,890注 58.25%、7/7
#   客让 0.25 买主队 1,536注 54.01%、7/7 季>50；不动子集   945注 57.57%、7/7
#   均以收盘盘口结算、扣走盘，样本 15 联赛 7 季、初盘水位差 0.20~0.45。
_ALLOWED_Q = {
    'home': {1, 2, 3, 4, 5, 7, 8},     # 0.25 0.50 0.75 1.00 1.25 1.75 2.00
    'away': {1, 2, 4, 6},              # 0.25 0.50 1.00 1.50
}

# 0.25 档（四分之一球）走"临场确认型"规则：方向固定为受让方。
QUARTER_Q = 1


def is_quarter_dog(line: float) -> bool:
    """是否为 0.25 档（仅此档强制买受让方，其余仍按买低水方）。"""
    return int(round(abs(line) * 4)) == QUARTER_Q


def dog_side(line: float) -> str:
    """受让方：主让→客队，客让→主队。"""
    return 'away' if line < 0 else 'home'


def line_ok(line: float) -> bool:
    """步4：盘口必须落在白名单档位内（按主让/客让分开）。"""
    giver = 'home' if line < 0 else 'away'
    q = int(round(abs(line) * 4))
    return q in _ALLOWED_Q[giver]


@dataclass(frozen=True)
class Verdict:
    status: str           # ok / no_line / ... 见 STAGE_TEXT
    side: str | None      # 'home' | 'away' | None
    line: float | None
    spread: float | None
    buy_water: float | None
    other_water: float | None
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == 'ok'


def judge(league: str, line: float, home_odds: float, away_odds: float,
          rest_days: int | None) -> Verdict:
    """五步判定，顺序执行，任一步不过即不做。

    line       : 主队视角盘口（负=主让，正=客让）
    home_odds  : 主队十进制赔率（如 1.81）
    away_odds  : 客队十进制赔率
    rest_days  : 下注方上一场联赛距今天数；None 表示未知（放行）
    """
    if league in WATCH_ONLY:
        # 观察联赛仅"结构档"这一格放行，其余照旧不出方向
        if not (league in STRUCTURE_QUOTA
                and is_structure(line, home_odds, away_odds)):
            return Verdict('watch_only', None, line, None, None, None,
                           STAGE_TEXT['watch_only'])
    if league not in LEAGUES and league not in STRUCTURE_QUOTA:
        return Verdict('league', None, line, None, None, None,
                       STAGE_TEXT['league'])
    if abs(line) < EPS:
        return Verdict('no_line', None, line, None, None, None, STAGE_TEXT['no_line'])

    hw, aw = water(home_odds), water(away_odds)
    if hw <= 0 or aw <= 0:
        return Verdict('no_odds', None, line, None, None, None, STAGE_TEXT['no_odds'])

    sp = spread(line, hw, aw)

    # 步3
    if not (LO - EPS <= abs(sp) <= HI + EPS):
        return Verdict('out_of_band', None, line, sp, None, None, STAGE_TEXT['out_of_band'])

    # 步4
    if not line_ok(line):
        return Verdict('line_branch', None, line, sp, None, None, STAGE_TEXT['line_branch'])

    # 方向：买水位低的一方（只看两边水位，不经让方/受让方二次映射）
    buy_home = hw < aw
    if abs(hw - aw) < EPS:            # 两边等水，理论上不会落在区间内
        return Verdict('out_of_band', None, line, sp, None, None, STAGE_TEXT['out_of_band'])

    # 步5：只看下注方休息
    if rest_days is not None and rest_days <= REST_MAX:
        return Verdict('rest', None, line, sp, None, None, STAGE_TEXT['rest'])

    # 0.25 档：方向固定为受让方（临场确认型规则，不看水位高低）
    if is_quarter_dog(line):
        d = dog_side(line)
        return Verdict('ok', d, line, sp,
                       hw if d == 'home' else aw,
                       aw if d == 'home' else hw,
                       STAGE_TEXT['ok'] + '（0.25档·买受让方，临场确认盘口未动）')

    side = 'home' if buy_home else 'away'
    return Verdict('ok', side, line, sp,
                   hw if buy_home else aw,
                   aw if buy_home else hw,
                   STAGE_TEXT['ok'])


# ---------------------------------------------------------------- 结算

def settle_home(margin: float) -> float:
    """主队让球盘结算。margin = 主队净胜球 + 主队视角盘口"""
    if margin >= 0.5 - EPS:
        return 1.0
    if margin >= 0.25 - EPS:
        return 0.5
    if margin > -0.25 + EPS:
        return 0.0
    if margin > -0.5 + EPS:
        return -0.5
    return -1.0


def settle(verdict: Verdict, home_goals: int, away_goals: int) -> float | None:
    """按推荐方向结算；未推荐返回 None。整球盘不会出现 ±0.5。"""
    if not verdict.ok:
        return None
    sh = settle_home(home_goals - away_goals + verdict.line)
    return sh if verdict.side == 'home' else -sh


def cover_rate(units) -> tuple[float, int, float]:
    """扣走盘赢盘率。返回 (赢盘率%, 有效场次, 净胜)"""
    w = sum(1.0 for u in units if u >= 1) + 0.5 * sum(1 for u in units if abs(u - 0.5) < EPS)
    l = sum(1.0 for u in units if u <= -1) + 0.5 * sum(1 for u in units if abs(u + 0.5) < EPS)
    n = int(w + l)
    return (100.0 * w / n if n else 0.0), n, w - l


# ---------------------------------------------------------------- 自检

def _self_test() -> None:
    # 浮点边界：0.20 恰好落在边界（主让，主队水位更低 -> 买主队）
    v = judge('E0', -0.5, 1.61, 1.81, 10)
    assert v.status == 'ok' and v.side == 'home', v
    assert abs(v.spread + 0.20) < 1e-9
    # 同样盘口，客队水位更低 -> 买客队（方向只跟水位走，不跟让球方走）
    v = judge('E0', -0.5, 1.81, 1.61, 10)
    assert v.status == 'ok' and v.side == 'away', v

    # 客让方向（0.50 在白名单内）：客队水位更低 -> 买客队
    v = judge('N1', 0.50, 1.83, 1.61, 6)
    assert v.status == 'ok' and v.side == 'away', v
    # 客让 0.75 赢盘率 52.0% → 已剔
    assert judge('N1', 0.75, 1.83, 1.61, 6).status == 'line_branch'
    # 客让 1.50 在白名单内
    v = judge('E0', 1.50, 1.80, 1.60, 8)
    assert v.status == 'ok' and v.side == 'away', v
    # 客让 1.25 已剔
    assert judge('E0', 1.25, 1.80, 1.60, 8).status == 'line_branch'
    # 客让 0.25 放行：方向固定受让方（主队），即便主队是低水也买主队
    v = judge('E0', 0.25, 1.61, 1.81, 8)
    assert v.status == 'ok' and v.side == 'home', v
    # 主让 0.25 放行：方向固定受让方（客队），即便客队是低水也买客队
    v = judge('E0', -0.25, 1.81, 1.61, 8)
    assert v.status == 'ok' and v.side == 'away', v
    # 主让 0.75 放行（买主队）
    v = judge('E0', -0.75, 1.60, 1.80, 8)
    assert v.status == 'ok' and v.side == 'home', v
    # 主让 1.0 放行（53.1%，按"主让全做"放回）；1.5 逐季不稳已剔；2.0 放行、2.25 剔除
    assert judge('E0', -1.0, 1.60, 1.80, 8).status == 'ok'
    assert judge('E0', -1.5, 1.60, 1.80, 8).status == 'line_branch'
    assert judge('E0', -2.0, 1.60, 1.80, 8).status == 'ok'
    assert judge('E0', -2.25, 1.60, 1.80, 8).status == 'line_branch'
    # 上限 0.45 边界放行，0.46 剔除
    assert judge('E0', -0.5, 1.55, 2.00, 8).status == 'ok'
    assert judge('E0', -0.5, 1.54, 2.01, 8).status == 'out_of_band'
    # 平手盘
    assert judge('E0', 0.0, 1.90, 1.90, 8).status == 'no_line'
    # 区间外
    assert judge('E0', -0.5, 1.70, 1.60, 8).status == 'out_of_band'
    # 休息 3 天
    assert judge('E0', -0.5, 1.61, 1.81, 3).status == 'rest'
    # 土超：只有结构档放行（主让 0.5 + 客队低水 + 水差 0.20）
    v = judge('T1', -0.5, 1.81, 1.61, 8)
    assert v.status == 'ok' and v.side == 'away', v
    assert judge('T1', -0.75, 1.81, 1.61, 8).status == 'watch_only'
    assert judge('T1', -0.5, 1.85, 1.81, 8).status == 'watch_only'
    assert judge('T1', -0.5, 1.40, 1.81, 8).status == 'watch_only'

    # 结算：整球盘无半赢半输
    for hg in range(0, 5):
        for ag in range(0, 5):
            r = settle_home(hg - ag - 1.0)
            assert abs(abs(r) - 0.5) > 1e-9, (hg, ag, r)

    # 结算方向：主队投注与客队投注互为相反数
    v = judge('E0', -0.5, 1.61, 1.81, 8)
    assert v.side == 'home'
    assert settle(v, 1, 1) == -1.0        # 主让0.5打平 -> 输
    assert settle(v, 2, 1) == 1.0         # 主让0.5赢1球 -> 赢
    v2 = judge('E0', -0.5, 1.81, 1.61, 8)
    assert settle(v2, 1, 1) == 1.0 and settle(v2, 2, 1) == -1.0
    print('自检通过')


if __name__ == '__main__':
    _self_test()
