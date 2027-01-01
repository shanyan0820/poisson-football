"""把采集器产出的 locked_open.csv 转成站点可直接读取的 JSON。

用法：
    python3 build_asian_water_feed.py \
        --lock locked_open.csv --out /tmp/pf/data/asian_water.json

输出结构（站点 index.html 直接消费）：
{
  "version": "asian-water-v1",
  "lo": 0.20, "hi": 0.45,
  "generated_at": "2026-12-06T18:40:00+08:00",
  "stats": {"total": 55, "recommended": 6, "watch_only": 5},
  "backtest": {"n": 6870, "rate": 55.09, "seasons": "7/7", "low": 51.90},
  "items": [
     {"league":"N1","league_cn":"荷甲","kickoff":"12-06 21:30",
      "home":"前进之鹰","away":"特温特","line":1.25,"spread":0.21,
      "side":"home","buy_water":0.81,"other_water":1.02,"rest":8,
      "confidence":{"level":"B","label":"中","stars":2,"hist_rate":55.8}}
  ],
  "watch": [{"league":"N1","home":"...","away":"...","spread":0.17}]
}
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

# 两步法：第一步 23 条出推荐与结算，第二步只出临场提示（维持/放弃/反手）
from base_pool_rules import (close_away_verdict, close_hint, POOL_CELLS, POOL_STATS,
                            POOL_CODES, LEAGUE_ALLOWED, CLOSE_VERSION,
                            LINE1_STATS, LINE1_ELO_MAX,
                            confidence_index, confidence_close,
                            CONFIDENCE_TIERS, CLOSE_CONFIDENCE_TIERS)
import elo_engine

LEAGUE_CN = {
    'E0': '英超', 'E1': '英冠', 'SP1': '西甲', 'SP2': '西乙',
    'I1': '意甲', 'I2': '意乙', 'D1': '德甲', 'D2': '德乙',
    'F1': '法甲', 'F2': '法乙', 'N1': '荷甲', 'P1': '葡超',
    'B1': '比甲', 'SC0': '苏超', 'G1': '希腊超',
}

# 底池 v3 · 12 个格子 · 15 联赛 · 7 季 · 平博初盘 · 扣走盘
BACKTEST = {'n': LINE1_STATS['n'], 'rate': LINE1_STATS['wr'], 'seasons': LINE1_STATS['pos'],
            'low': LINE1_STATS['low'], 'eff': LINE1_STATS['eff'], 'net': LINE1_STATS['net'],
            'water': LINE1_STATS['water'], 'break': LINE1_STATS['break'],
            'band': '线1 · 初盘锁定价结算'}
LINE2_STATS = {'n': 4278, 'eff': 3645.0, 'wr': 55.68, 'pos': '5/7', 'low': 54.5,
               'net': 414.0, 'water': 0.818, 'break': 55.01,
               'band': '线2 · 收盘即时价结算'}


def _en2zh() -> dict:
    """英文队名 -> 中文队名，用于临场提示文案。"""
    path = Path(__file__).resolve().parent / '球队中英对照.json'
    if not path.exists():
        return {}
    try:
        zh2en = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, OSError):
        return {}
    return {str(v): k for k, v in zh2en.items()}


_EN2ZH = _en2zh()


def _cn(team: str) -> str:
    return _EN2ZH.get((team or '').strip(), team)


# 信心指数：按初盘水位差绝对值分三档（15 联赛 7 季回测，扣走盘）
#   0.30~0.45  1,975 场 57.7%
#   0.25~0.29  1,990 场 55.9%
#   0.20~0.24  2,905 场 52.8%
CONFIDENCE_BANDS = (
    (0.30, 'A', '高', 3, 57.7),
    (0.25, 'B', '中', 2, 55.9),
    (0.20, 'C', '低', 1, 52.8),
)


def confidence(spread_abs: float) -> dict:
    for lo, level, label, stars, hist in CONFIDENCE_BANDS:
        if spread_abs >= lo - 1e-9:
            return {'level': level, 'label': label, 'stars': stars, 'hist_rate': hist}
    return {'level': 'C', 'label': '低', 'stars': 1, 'hist_rate': 52.8}

# ── 结构档 ─────────────────────────────────────────────────────────────
# 主让 0.5（初盘 line=-0.50）+ 客队低水 + 水位差 0.20~0.45，剔除荷甲该格。
# 15 联赛 7 季（1920~2526）：831 注，赢盘 58.36%，ROI +6.24%，6/7 季为正，
# 训练段 +4.7%、样本外（2425+2526）185 注 +11.7%。
# 决策为「结构档 + 常规档」两组并列展示：结构档信心 +1 星（上限 4 星），
# hist_rate 改用结构档自身的历史赢盘率，普通档仍按水位差分三档。
STRUCTURE_RULE = {
    'label': '结构档',
    'n': 831, 'rate': 58.36, 'roi': 6.24, 'seasons': '6/7', 'out_of_sample': 11.7,
    'note': '主让 0.5 + 客队低水 + 水位差 0.20~0.45（15 联赛，剔荷甲该格）',
    'exclude_div': ['N1'],
    'star_bonus': 1, 'max_stars': 4,
    'quota': {},   # 土超已彻底剔除（2026-12-15），配额一并清空
}


def is_structure(div: str, line: float, spread_abs: float,
                 home_water: float, away_water: float) -> bool:
    """结构档判定：只认初盘口径，客队低水，水差落在 0.20~0.45，15 联赛（剔荷甲）。"""
    return (abs(line + 0.50) < 1e-9
            and away_water < home_water - 1e-9
            and 0.20 - 1e-9 <= spread_abs <= 0.45 + 1e-9
            and div not in STRUCTURE_RULE['exclude_div'])


def structure_stats(div: str) -> dict:
    """结构档历史数字：15 联赛统一用主口径。"""
    return STRUCTURE_RULE['quota'].get(div, STRUCTURE_RULE)


def structure_confidence(base: dict, div: str) -> dict:
    stars = min(STRUCTURE_RULE['max_stars'], base['stars'] + STRUCTURE_RULE['star_bonus'])
    return {**base, 'stars': stars, 'hist_rate': structure_stats(div)['rate'],
            'structure': True, 'structure_label': STRUCTURE_RULE['label']}


# 临场信号：同向水差≥0.20买原方向；反向≤−0.25改买收盘低水的对方。
FINAL_RULE = {
    'when': '开赛前 1 小时内首采（T−60），T−8 复核',
    'basis': 'close',
    'version': CLOSE_VERSION,
    'note': '开球前 1 小时内首次采集到的盘口水位即可给出结论；开球前 8 分钟再采一次，'
            '采到就用更新的盘口覆盖前者，采不到沿用第一次的结果；'
            '同向水差≥0.20买原方向，反向水差≤−0.25改买对方；'
            '可买场次按实际买入方向的收盘盘口 + 收盘水位结算，其余仅标注不下注。',
}


# 临场三档（五步筛选 6,680 场，临场盘口结算、扣走盘，basis=hint_only）
#   情形1 初盘让球方高水（买受让方，2,394 场 + 升盘 140 场）：
#     临场让球方仍高水        -> 优秀 2,291 场 54.34%、ROI +1.22%、7/7 季>50、最低季 51.2
#     水位翻低水但盘口没变     -> 达标   568 场 50.49%、ROI +1.90%
#     水位翻低水且降盘         -> 放弃 1,184 场 49.57%、ROI +1.47%
#     升盘（140 场）           -> 不明，沿用初盘
#   情形2 初盘让球方低水（买让球方，2,410 场）：
#     盘口没变                -> 达标 1,275 场 52.73%、ROI +0.62%、6/7 季>50
#     升盘（让球加深）         -> 放弃 1,135 场 49.00%、ROI -1.71%、1/7 季>50
#     降盘（87 场）            -> 不明，沿用初盘
#   合并档位：优秀 2,291 / 达标 1,843 / 放弃 2,319 / 不明 227
LATE_TIERS = {
    'keep_strong': {'tier': '优秀', 'n': 2291, 'rate': 54.34, 'roi': 1.22, 'low': 51.2, 'pos': 7},
    'keep_weak': {'tier': '达标', 'n': 1843, 'rate': 52.04, 'roi': 1.03, 'low': 47.8, 'pos': 5},
    'drop': {'tier': '放弃', 'n': 2319, 'rate': 49.28, 'roi': -0.19, 'low': 45.5, 'pos': 3},
    'unknown': {'tier': '不明', 'n': 227, 'rate': 52.36, 'roi': -1.32, 'low': 40.3, 'pos': 4},
}


def hint_tier(buy_is_giver: bool, open_line: float, late_line: float,
              buy_late: float, other_late: float) -> str:
    """按初盘让球方水向 × 临场盘口/水位变化给出临场档位键。"""
    dline = abs(late_line) - abs(open_line)
    move = 'up' if dline > 1e-9 else 'down' if dline < -1e-9 else 'flat'
    high = buy_late > other_late + 1e-9
    if buy_is_giver:
        if move == 'up':
            return 'drop'
        if move == 'flat':
            return 'keep_weak'
        return 'unknown'
    if move == 'up':
        return 'unknown'
    if not high:
        return 'keep_strong'
    return 'keep_weak' if move == 'flat' else 'drop'


TIER_VERDICT = {'优秀': '维持买入·信号强', '达标': '维持买入·信号一般',
                '放弃': '放弃·信号已废', '不明': '维持买入·信号不明'}


LATE_BACKTEST = {
    'alive': {'n': 1655, 'rate': 56.10,
              'note': '截止收盘仍为我方低水且水位差≥0.20'},
    'dead': {'n': 5195, 'rate': 49.29,
             'note': '收盘我方变高水或水位差<0.20'},
}


# 收盘预案：初盘锁定后，开球前最后一次观测只做两种动作——按原方向买 / 放弃。
# 15 联赛 7 季 6,850 场（football-data 开盘+收盘平博双全），收盘盘口+收盘价结算、扣走盘
#   开盘水差≥0.25 且买的是让球方（让球方低水）：2,617 场 → 收盘存活 27.9%，
#       存活段 731 场 60.1%、净 +48.4、ROI +6.6%，7 季 5 季为正
#   开盘水差≥0.25 且买的是受让方（受让方低水）：1,319 场 → 存活 20.6%，
#       存活段 272 场 54.4%、净 +20.5
#   开盘水差 0.20~0.24：2,914 场 → 存活 22.4%，存活段 652 场仅 49.8%、净 -41.5
#   反手买对面：43.4%~50.3%，任何档位都不做
CLOSING_PLAN = {
    'S': {'level': 'S', 'tier': '强档 · 买让球方低水',
          'alive_rate': 27.9, 'alive_hist': 60.1, 'keep_hist': 61.8, 'move_hist': 47.6},
    'B': {'level': 'B', 'tier': '中档 · 买受让方低水',
          'alive_rate': 20.6, 'alive_hist': 54.4, 'keep_hist': 62.7, 'move_hist': 47.4},
    'C': {'level': 'C', 'tier': '⭐档 0.20~0.24',
          'alive_rate': 22.4, 'alive_hist': 49.8, 'keep_hist': 49.0, 'move_hist': 50.0},
}

# 收盘大白话口径（15 联赛 7 季 6,850 场，平博开盘+收盘双全，收盘盘口+收盘价结算、扣走盘）
#   存活（仍我方低水且水差≥0.20）1,655 场 56.1%
#   存活 + 盘口没动 1,380 场 57.0%；开盘≥0.25 时 837 场 61.8%
#   存活 + 盘口动了（升或降）275 场 51.6%；开盘≥0.25 时 166 场 47.6%
#   我方翻成高水 1,199 场，买原向 42.2%
#   水差缩到 0.20 以下 3,996 场 48.5%
#   存活 + 我方赔率≥0.86 88 场 52.7%
#   买对方：全样本 49.1%、ROI -3.3%；分支最好的 51.6%~51.9%，逐季在 25%~100% 乱跳，样本 70~117 场，不做
CLOSING_PLAYBOOK = [
    {'cond': '盘口没动 + 仍是我方低水 + 水差≥0.20', 'action': '维持买入', 'hist': 57.0},
    {'cond': '盘口升或降（让球数变了）', 'action': '放弃', 'hist': 47.6},
    {'cond': '我方水位反超成高水', 'action': '放弃', 'hist': 42.2},
    {'cond': '水差缩到 0.20 以下', 'action': '放弃', 'hist': 48.5},
    {'cond': '我方赔率涨到 0.86 以上', 'action': '放弃', 'hist': 52.7},
    {'cond': '买对方', 'action': '不做', 'hist': 49.1},
]


def closing_plan(spread_abs: float, buy_is_giver: bool, team: str = '') -> dict:
    """初盘提示用：按开盘水差与买入侧给收盘动作预案（临场按阈值判断）。"""
    if spread_abs < 0.25 - 1e-9:
        key = 'C'
    else:
        key = 'S' if buy_is_giver else 'B'
    plan = dict(CLOSING_PLAN[key])
    name = team or '我方'
    plan['plain'] = f'{name}：开赛前 1 小时按临场盘口给最终建议。'
    return plan


# 收盘情形表（15 联赛 7 季 6,850 场，平博开盘+收盘双全，收盘盘口+收盘价结算、扣走盘）
# 已剔除"变化过大"（|让球变化|≥0.5 球或盘口换向）的场次
CLOSING_CASES = {
    'A1': {'name': '让球方·升盘（让球加深）', 'action': '维持买入', 'hist': 54.8, 'n': 114},
    'A2': {'name': '让球方·水位升到高水', 'action': '放弃', 'hist': 49.8, 'n': 652},
    'A3': {'name': '让球方·盘口不变、仍低水', 'action': '维持买入', 'hist': 54.0, 'n': 1848},
    'A4': {'name': '让球方·降盘且翻高水', 'action': '放弃', 'hist': 49.3, 'n': 1184},
    'A6': {'name': '让球方·降盘但仍低水', 'action': '放弃（偏弱）', 'hist': 51.4, 'n': 386},
    'A5': {'name': '让球方·升盘且翻高水', 'action': '维持买入（小样本）', 'hist': 54.2, 'n': 44},
    'B1': {'name': '受让方·受让减少或不再受让', 'action': '维持买入', 'hist': 58.4, 'n': 57},
    'B2': {'name': '受让方·受让增多且水位翻高', 'action': '买对方', 'hist': 54.3, 'n': 779},
    'B3': {'name': '受让方·受让增多、仍低水', 'action': '放弃', 'hist': 48.5, 'n': 273},
    'B4': {'name': '受让方·盘口不变、仍低水', 'action': '维持买入', 'hist': 52.3, 'n': 882},
    'B5': {'name': '受让方·受让减少且翻高水', 'action': '放弃', 'hist': 35.0, 'n': 13},
    'B6': {'name': '受让方·盘口不变但翻高水', 'action': '放弃', 'hist': 50.1, 'n': 397},
}


# 收盘观测门槛：60 分钟内即可（首采提前到 T-60）。
# 按开球时间划线：2026-12-19 18:00 及以后开球的场次用 60 分钟口径，
# 更早的历史场次仍按 30 分钟口径，避免新门槛回溯改写既有收盘判定与赛后统计。
LATE_MAX_LEAD = 1.0
LATE_MAX_LEAD_LEGACY = 0.5

# 决策价窗口：开球前 45~90 分钟。收盘采集时刻不固定（巡检一小时一趟），
# 真正收盘价往往在开球前 8 分钟内，来不及下单；该窗口取「窗口内最晚一次快照」作为
# 可执行价格。收盘价继续采集，只用于复盘与 CLV，不作为下注依据。
DECISION_MIN_LEAD = 0.75
DECISION_MAX_LEAD = 1.5
DECISION_WINDOW_CN = '开球前45~90分钟'
LATE_RULE_START = '2026-12-19 18:00'


def late_lead_limit(kickoff: str | None) -> float:
    """kickoff 形如 '2026-12-19 20:30'；开球时间在划线之后用 60 分钟门槛。"""
    return LATE_MAX_LEAD if (kickoff or '') >= LATE_RULE_START else LATE_MAX_LEAD_LEGACY


def _final_due(date: str, time: str) -> str:
    try:
        dt = datetime.fromisoformat(f"{date}T{time}") - timedelta(minutes=60)
        return dt.strftime('%m-%d %H:%M')
    except (ValueError, TypeError):
        return '开赛前 60 分钟'


def closing_case(buy_is_giver: bool, open_line: float, close_line: float,
                 buy_close: float, other_close: float) -> str:
    """按"低水方类型 × 收盘盘口方向 × 收盘水位"定位情形编号。"""
    dline = abs(close_line) - abs(open_line)
    sign_flip = (close_line * open_line < 0) and abs(close_line) > 1e-9 and abs(open_line) > 1e-9
    big = abs(dline) >= 0.5 - 1e-9 or sign_flip
    move = 'up' if dline > 0.01 else 'down' if dline < -0.01 else 'flat'
    high = buy_close > other_close + 1e-9
    if buy_is_giver:
        if move == 'up':
            return 'A1' if not high else 'A5'
        if move == 'flat':
            return 'A2' if high else 'A3'
        return 'A4' if high else 'A6'
    if move == 'up':
        return 'B2' if high else 'B3'
    if move == 'flat':
        return 'B6' if high else 'B4'
    return 'B5' if high else 'B1'


def late_signals(log_path: Path) -> dict:
    """每场取最晚一次观测，作为临场/收盘代理。返回 {key: {...}}"""
    if not log_path.exists():
        return {}
    rows = list(csv.DictReader(log_path.open(encoding='utf-8-sig')))
    latest = {}
    for r in rows:
        mid = r.get('match_id') or f"{r.get('Div')}|{r.get('HomeTeam')}|{r.get('AwayTeam')}"
        lead = float(r.get('lead_hours') or 999)
        if mid not in latest or lead < latest[mid][0]:
            latest[mid] = (lead, r)
    out = {}
    for mid, (lead, r) in latest.items():
        try:
            line = float(r['pin_live_line'])
            hw = float(r['pin_live_h'])
            aw = float(r['pin_live_a'])
        except (ValueError, KeyError):
            continue
        sp = round((hw - aw) if line < 0 else (aw - hw), 4)
        out[mid] = {'lead_hours': round(lead, 1), 'line': line,
                    'spread': sp, 'home_water': hw, 'away_water': aw,
                    'snapshot_at': (r.get('snapshot_at') or '')}
    return out


def daily_signals(log_path: Path) -> dict:
    """页面「机构盘口」口径：开球前最近一次 15 点档（每日采集）的平博即时盘口。

    15 点档 = 快照时刻落在 14:00~17:00 的采集批次（实测为 15:03~15:25 等）；
    该场没有 15 点档快照时，退回「距开球 ≥2 小时的最晚一条快照」，仍属非临场价；
    两者都没有就返回空，页面显示 "—"。结算口径不受影响，仍用开球前收盘。
    """
    best: dict[str, dict] = {}
    alt: dict[str, dict] = {}
    with log_path.open(encoding='utf-8-sig', newline='') as fh:
        for r in csv.DictReader(fh):
            mid = r.get('match_id') or ''
            try:
                at = datetime.fromisoformat(r['snapshot_at'])
                line = float(r['pin_live_line'])
                hw = float(r['pin_live_h'])
                aw = float(r['pin_live_a'])
                lead = float(r['lead_hours'])
            except (KeyError, TypeError, ValueError):
                continue
            row = {'line': line, 'home_water': hw, 'away_water': aw,
                   'at': at.strftime('%m-%d %H:%M'), 'lead_hours': lead}
            hh = at.hour + at.minute / 60.0
            if 14.0 <= hh <= 17.0 and (mid not in best or at > best[mid]['_at']):
                best[mid] = dict(row, _at=at)
            if lead >= 2.0 and (mid not in alt or at > alt[mid]['_at']):
                alt[mid] = dict(row, _at=at)
    out: dict[str, dict] = {}
    for mid in set(best) | set(alt):
        src = best.get(mid) or alt.get(mid)
        out[mid] = {k: v for k, v in src.items() if k != '_at'}
    return out


def decision_signals(log_path: Path) -> dict:
    """每场取「开球前 45~90 分钟」窗口内最晚一次观测，作为可执行的决策价。

    窗口外的一律不取：早于 90 分钟的价格离收盘太远，晚于 45 分钟来不及下单。
    没有落在窗口内的快照则该场无决策价，页面显示「无决策价」，不得用初盘或收盘冒充。
    """
    if not log_path.exists():
        return {}
    rows = list(csv.DictReader(log_path.open(encoding='utf-8-sig')))
    picked = {}
    for r in rows:
        mid = r.get('match_id') or f"{r.get('Div')}|{r.get('HomeTeam')}|{r.get('AwayTeam')}"
        try:
            lead = float(r.get('lead_hours') or 999)
        except (TypeError, ValueError):
            continue
        if not (DECISION_MIN_LEAD - 1e-9 <= lead <= DECISION_MAX_LEAD + 1e-9):
            continue
        if mid not in picked or lead < picked[mid][0]:
            picked[mid] = (lead, r)
    out = {}
    for mid, (lead, r) in picked.items():
        try:
            line = float(r['pin_live_line'])
            hw = float(r['pin_live_h'])
            aw = float(r['pin_live_a'])
        except (ValueError, KeyError):
            continue
        sp = round((hw - aw) if line < 0 else (aw - hw), 4)
        out[mid] = {'lead_hours': round(lead, 1), 'line': line,
                    'spread': sp, 'home_water': hw, 'away_water': aw,
                    'snapshot_at': (r.get('snapshot_at') or '')}
    return out


def decision_hint(info: dict, side: str, open_line: float, rule_code: str | None,
                  buy_team: str, other_team: str, open_buy: float) -> dict:
    """决策价判定：沿用同一套 g 口径，只换数据时点；文案用「可买/观察」，不写收盘。"""
    f_buy = info['home_water'] if side == 'home' else info['away_water']
    f_other = info['away_water'] if side == 'home' else info['home_water']
    hint = close_hint(f_buy, f_other, buy_team=buy_team, other_team=other_team,
                      close_line=info['line'], open_line=open_line,
                      cell=rule_code, open_buy=open_buy, rec_side=side)
    direction = hint['direction']
    close_side = ('away' if side == 'home' else 'home') if direction == 'reverse' else side
    actual_buy = f_other if direction == 'reverse' else f_buy
    actual_other = f_buy if direction == 'reverse' else f_other
    label = (hint['label'].replace('收盘可买', '可买')
             if hint['tier'] == 'buy' else hint['label'])
    return {
        'status': 'ready', 'window': DECISION_WINDOW_CN,
        'lead_hours': info['lead_hours'], 'line': info['line'],
        'home_water': round(info['home_water'], 2),
        'away_water': round(info['away_water'], 2),
        'tier': hint['tier'], 'verdict': label, 'label': label,
        'side': close_side, 'origin_side': side, 'direction': direction,
        'buy_water': round(actual_buy, 2), 'other_water': round(actual_other, 2),
        'signed_gap': hint['signed_gap'], 'close_gap': hint['close_gap'],
        'line_dH': hint.get('line_dH'),
        'why': hint['why'], 'settle': 'decision',
    }


def _aliases() -> dict:
    path = Path(__file__).resolve().parent / 'data' / 'team_aliases.json'
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding='utf-8'))


def build(lock: Path, log_path: Path | None = None) -> dict:
    rows = list(csv.DictReader(lock.open(encoding='utf-8-sig')))
    late = late_signals(log_path) if log_path else {}
    decision = decision_signals(log_path) if log_path else {}
    daily = daily_signals(log_path) if log_path else {}
    items, late_items, watch, open_lines = [], [], [], []
    for r in rows:
        if r.get('Div') not in LEAGUE_CN:
            continue    # 只做 15 个联赛；土超等白名单外联赛（含历史台账残留）一律不进 feed
        try:
            line = float(r['pin_open_line'] or 0)
            hw = float(r['pin_open_h'])
            aw = float(r['pin_open_a'])
            sp = float(r['pin_open_spread'])
        except (ValueError, KeyError):
            continue
        rec = {
            'league': r['Div'], 'league_cn': LEAGUE_CN.get(r['Div'], r['Div']),
            'date': r['Date'], 'time': r['Time'],
            'kickoff': f"{r['Date'][5:]} {r['Time']}",
            'match_id': r.get('match_id') or None,
            'frozen_at': r.get('snapshot_at') or None,
            'home': r['HomeTeam'], 'away': r['AwayTeam'],
            'line': line, 'spread': sp,
        }
        # 全部场次的平博初盘（不限是否推荐），供首页「机构盘口」统一取平博口径。
        open_lines.append({k: rec[k] for k in ('league', 'league_cn', 'date', 'time',
                                               'kickoff', 'match_id', 'home', 'away',
                                               'line', 'spread')}
                          | {'home_water': hw, 'away_water': aw})
        if r.get('watch_only') == '1':
            watch.append({**rec})
            continue
        # ---------------- 双线：线1（模型推荐，初盘价） × 线2（临场观察，即时价）
        is_line1 = str(r.get('final') or '') == '1'
        side1 = ('home' if r.get('pick_side') == 'HOME'
                 else 'away' if r.get('pick_side') == 'AWAY' else None)
        rule_code = (r.get('rule_no') or '').strip() or None
        if rule_code not in POOL_CELLS:
            rule_code = None
        info = late.get(r.get('match_id') or '')
        fresh = bool(info) and info['lead_hours'] <= late_lead_limit(
            f"{rec['date']} {rec['time']}") + 1e-9
        ed_away = elo_engine.away_diff(r['Div'], rec['home'], rec['away'])
        v2 = (close_away_verdict(info['home_water'], info['away_water'], ed_away)
              if fresh else None)
        line2_buy = bool(v2 and v2['tier'] == 'buy')
        if not is_line1 and not line2_buy:
            continue    # 既不是模型推荐、临场观察也没选中 → 不进推荐列表
        if is_line1:
            rec.update({
                'side': side1,
                'buy_water': hw if side1 == 'home' else aw,
                'other_water': aw if side1 == 'home' else hw,
                'rest': int(r['rest_pick']) if r.get('rest_pick') else None,
                # 命中的是底池哪个盘口档（仅展示依据，不参与判定）
                'rule': ({'code': rule_code} if rule_code else None),
                'elo_diff': float(r['elo_diff']) if r.get('elo_diff') else None,
            })
        else:
            rec.update({'side': None, 'buy_water': None, 'other_water': None,
                        'rest': None, 'rule': None, 'close_only': True,
                        'elo_diff': float(r['elo_diff']) if r.get('elo_diff') else None})
        rec['elo_away_diff'] = ed_away
        # 机构盘口：统一取 15 点档（每日采集）的平博即时盘口，页面每天下午 3 点后即为最新值
        if rec['match_id'] in daily:
            rec['inst'] = daily[rec['match_id']]
        # 信心指数：线1 用初盘（盘口结构 + 初盘水差）；线2 无初盘推荐，只用收盘水差。
        rec['confidence'] = (confidence_index(line, sp) if is_line1
                             else confidence_close(v2['gap'] if v2 else None))
        rec['final'] = {'due': _final_due(rec['date'], rec['time'])}
        if fresh:
            aw_ = round(info['away_water'], 2)
            hw_ = round(info['home_water'], 2)
            direction = None
            if v2['tier'] == 'buy':
                direction = 'same' if side1 in (None, 'away') else 'reverse'
                fb, fo, close_side = aw_, hw_, 'away'
                label = '可买 ' + _cn(rec['away'])
            else:
                close_side = side1
                fb, fo = (hw_, aw_) if side1 == 'home' else (aw_, hw_) if side1 == 'away' else (None, None)
                label = '观察'
            rec['final'].update({
                'status': 'ready', 'tier': v2['tier'], 'verdict': label, 'label': label,
                'why': v2['why'], 'side': close_side, 'origin_side': side1,
                'direction': direction, 'line': info['line'],
                'buy_water': fb, 'other_water': fo,
                'home_water': hw_, 'away_water': aw_,
                'close_gap': v2['gap'], 'signed_gap': round(hw_ - aw_, 2),
                'away_elo_diff': None if ed_away is None else round(float(ed_away), 1),
                'settle': 'close', 'close_version': CLOSE_VERSION,
                'lead_hours': info['lead_hours'],
            })
            rec['late'] = {
                'lead_hours': info['lead_hours'], 'line': info['line'],
                'spread': info['spread'],
                'buy_water': aw_, 'other_water': hw_,
                'home_water': hw_, 'away_water': aw_,
                'side': close_side, 'origin_side': side1, 'direction': direction,
                'tier': v2['tier'], 'verdict': label, 'label': label, 'why': v2['why'],
                'settle': 'close', 'close_version': CLOSE_VERSION,
                'close_gap': v2['gap'],
            }
        else:
            passed = False
            try:
                passed = (datetime.fromisoformat(f"{rec['date']}T{rec['time']}")
                          <= datetime.now() - timedelta(minutes=30))
            except (ValueError, TypeError):
                passed = False
            if passed:
                rec['final'].update({'status': 'missing',
                                     'verdict': '缺最终推荐（无临场采集，沿用初盘）'})
            else:
                rec['final'].update({'status': 'pending', 'verdict': '待定（暂按初盘）'})
        rec['decision'] = {'status': 'missing' if not fresh else 'ready',
                           'tier': rec['final'].get('tier'),
                           'settle': 'close', 'line': (info or {}).get('line')}
        # items 只放线1（模型推荐）；线2 独立选中的场次单独一列，由首页合并展示
        (items if is_line1 else late_items).append(rec)

    # 自检：线1 方向/水位/ELO、线2 三门槛与实际买入方向。
    for it in items + late_items:
        if it.get('side'):
            if not it['buy_water'] < it['other_water']:
                raise SystemExit(f"线1 方向自检失败：{it['home']} vs {it['away']}")
            if it.get('elo_diff') is None or float(it['elo_diff']) > LINE1_ELO_MAX + 1e-9:
                raise SystemExit(f"线1 ELO 门槛自检失败：{it['home']} vs {it['away']}")
        fin = it.get('final') or {}
        if fin.get('status') != 'ready':
            continue
        if fin.get('close_version') != CLOSE_VERSION:
            raise SystemExit(f"收盘版本自检失败：{it['home']} vs {it['away']}")
        if fin.get('home_water') is None or fin.get('away_water') is None:
            raise SystemExit(f"收盘双方水位缺失：{it['home']} vs {it['away']}")
        if fin.get('tier') == 'buy':
            if fin.get('side') != 'away':
                raise SystemExit(f"线2 只买客队，方向自检失败：{it['home']} vs {it['away']}")
            if fin.get('direction') not in ('same', 'reverse'):
                raise SystemExit(f"线2 实际方向自检失败：{it['home']} vs {it['away']}")
            if abs(float(fin['home_water']) - float(fin['away_water'])) < 0.20 - 5e-3:
                raise SystemExit(f"线2 水差自检失败：{it['home']} vs {it['away']}")
            if not float(fin['away_water']) < float(fin['home_water']):
                raise SystemExit(f"线2 客队必须是低水：{it['home']} vs {it['away']}")
            ed = fin.get('away_elo_diff')
            if ed is None or float(ed) > 30.0 + 1e-9:
                raise SystemExit(f"线2 ELO 门槛自检失败：{it['home']} vs {it['away']}")
        elif fin.get('direction') is not None:
            raise SystemExit(f"观察场误带买入方向：{it['home']} vs {it['away']}")

    items.sort(key=lambda x: x['kickoff'])
    late_items.sort(key=lambda x: x['kickoff'])
    return {
        'version': 'asian-water-v3-base-pool',
        'lo': 0.10, 'hi': None,
        'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'stats': {'total': len(rows), 'recommended': len(items), 'watch_only': len(watch),
                  'open_lines': len(open_lines),
                  'model': len(items),
                  'close_buy': (sum(1 for x in items if (x.get('final') or {}).get('tier') == 'buy')
                                + sum(1 for x in late_items
                                      if (x.get('final') or {}).get('tier') == 'buy'))},
        'open_lines': open_lines,
        'aliases': _aliases(),
        'backtest': BACKTEST,
        'pool': POOL_STATS,
        'rules': {'line1': {'elo_max': LINE1_ELO_MAX, **LINE1_STATS},
                  'line2': {'away_gap_min': 0.20, 'away_elo_max': 30.0, **LINE2_STATS}},
        'rule_set': 'base-pool-v4（宽池水差＋客队低水ELO双线）',
        'confidence_rule': {
            'basis': '6 季（1920/2122/2223/2324/2425/2526，剔 2021）；线1 用初盘结构+水差，线2 用收盘水差',
            'tiers': {k: {f: v[f] for f in ('label', 'stars', 'n', 'wr', 'pos', 'rule')}
                      for k, v in CONFIDENCE_TIERS.items()},
            'close_tiers': {k: {f: v[f] for f in ('label', 'stars', 'n', 'wr', 'rule')}
                            for k, v in CLOSE_CONFIDENCE_TIERS.items()},
        },
        'close_version': CLOSE_VERSION,
        'inst_rule': {'basis': '页面机构盘口统一取开球前最近一次 15 点档（每日采集）的平博即时盘口，'
                               '开球前不再刷新；结算口径不变，仍按开球前收盘结算'},
        'final_rule': FINAL_RULE,
        'items': items,
        'late_items': late_items,
        'watch': watch,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--lock', default='locked_open.csv')
    ap.add_argument('--out', default='data/asian_water.json')
    ap.add_argument('--log', default='yapan_log.csv')
    a = ap.parse_args()
    data = build(Path(a.lock), Path(a.log))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    s = data['stats']
    print(f"✓ {out}  总{s['total']}场 / 推荐{s['recommended']}条 / 观察{s['watch_only']}场"
          f" / 结构档{s.get('structure', 0)}条")


if __name__ == '__main__':
    main()
