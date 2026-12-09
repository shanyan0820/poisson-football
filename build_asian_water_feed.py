"""把采集器产出的 locked_open.csv 转成站点可直接读取的 JSON。

用法：
    python3 build_asian_water_feed.py \
        --lock locked_open.csv --out /tmp/pf/data/asian_water.json

输出结构（站点 index.html 直接消费）：
{
  "version": "asian-water-v1",
  "lo": 0.20, "hi": 0.40,
  "generated_at": "2026-12-06T18:40:00+08:00",
  "stats": {"total": 55, "recommended": 6, "watch_only": 5},
  "backtest": {"n": 5824, "rate": 54.66, "seasons": "7/7", "low": 51.64},
  "items": [
     {"league":"N1","league_cn":"荷甲","kickoff":"12-06 21:30",
      "home":"前进之鹰","away":"特温特","line":1.25,"spread":0.21,
      "side":"home","buy_water":0.81,"other_water":1.02,"rest":8,
      "confidence":{"level":"B","label":"中","stars":2,"hist_rate":55.8}}
  ],
  "watch": [{"league":"T1","home":"...","away":"...","spread":0.17}]
}
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

LEAGUE_CN = {
    'E0': '英超', 'E1': '英冠', 'SP1': '西甲', 'SP2': '西乙',
    'I1': '意甲', 'I2': '意乙', 'D1': '德甲', 'D2': '德乙',
    'F1': '法甲', 'F2': '法乙', 'N1': '荷甲', 'P1': '葡超',
    'B1': '比甲', 'SC0': '苏超', 'G1': '希腊超', 'T1': '土超',
}

# 15 联赛 0.20 起 · 7 季 · 平博初盘 · 扣走盘
BACKTEST = {'n': 5824, 'rate': 54.66, 'seasons': '7/7', 'low': 51.64, 'band': '0.20~0.40'}

# 信心指数：按初盘水位差绝对值分三档（15 联赛 7 季回测，扣走盘）
#   0.30~0.40  1,737 场 57.1%
#   0.25~0.29  1,848 场 55.8%
#   0.20~0.24  2,649 场 51.8%
CONFIDENCE_BANDS = (
    (0.30, 'A', '高', 3, 57.1),
    (0.25, 'B', '中', 2, 55.8),
    (0.20, 'C', '低', 1, 51.8),
)


def confidence(spread_abs: float) -> dict:
    for lo, level, label, stars, hist in CONFIDENCE_BANDS:
        if spread_abs >= lo - 1e-9:
            return {'level': level, 'label': label, 'stars': stars, 'hist_rate': hist}
    return {'level': 'C', 'label': '低', 'stars': 1, 'hist_rate': 51.8}


# 临场信号（收盘/最近观测）：收盘我方仍低水且 |水位差| >= 0.20 -> 存活
FINAL_RULE = {
    'when': '开赛前 1 小时',
    'basis': 'settle_on_final',
    'note': '每场推荐在开球前 1 小时按当时的盘口与水位给出最终推荐（维持/放弃/买对方），结算页按最终推荐计。'
            '开球前若未采集到 1 小时内的观测，则沿用初盘并标注“未经临场确认”。',
}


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
    if key == 'C':
        plan['plain'] = (f'临场提示：{name} 本档收盘即便存活也只有 {plan["keep_hist"]}%，'
                         '盘口不变也一样 → 建议放弃；买对方不做（全样本 49.1%）。')
    else:
        plan['plain'] = (f'临场提示：{name} 盘口不变、赔率＜0.86、仍是低水（水差≥0.20）→ 建议维持买入'
                         f'（历史 {plan["keep_hist"]}%）；'
                         f'盘口升或降 或 赔率涨到 0.86 以上 或 翻成高水 或 水差＜0.20 → 建议放弃'
                         f'（盘口动了只剩 {plan["move_hist"]}%）；买对方不做（40~52%，逐季不稳）。')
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


def _final_due(date: str, time: str) -> str:
    try:
        dt = datetime.fromisoformat(f"{date}T{time}") - timedelta(hours=1)
        return dt.strftime('%m-%d %H:%M')
    except (ValueError, TypeError):
        return '开赛前 1 小时'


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
                    'spread': sp, 'home_water': hw, 'away_water': aw}
    return out


def build(lock: Path, log_path: Path | None = None) -> dict:
    rows = list(csv.DictReader(lock.open(encoding='utf-8-sig')))
    late = late_signals(log_path) if log_path else {}
    items, watch = [], []
    for r in rows:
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
        if r.get('watch_only') == '1':
            watch.append({**rec})
            continue
        if r.get('final') != '1':
            continue
        side = 'home' if r['pick_side'] == 'HOME' else 'away'
        buy_is_giver = (line < 0 and side == 'home') or (line > 0 and side == 'away')
        rec.update({
            'side': side,
            'buy_water': hw if side == 'home' else aw,
            'other_water': aw if side == 'home' else hw,
            'rest': int(r['rest_pick']) if r.get('rest_pick') else None,
            'confidence': confidence(abs(sp)),
            'closing_plan': closing_plan(abs(sp), buy_is_giver,
                                          r['HomeTeam'] if side == 'home' else r['AwayTeam']),
        })
        info = late.get(r.get('match_id') or '')
        rec['final'] = {'due': _final_due(rec['date'], rec['time'])}
        if info and info['lead_hours'] <= 1.5 + 1e-9:
            f_buy = info['home_water'] if side == 'home' else info['away_water']
            f_other = info['away_water'] if side == 'home' else info['home_water']
            fcase = closing_case(buy_is_giver, line, info['line'], f_buy, f_other)
            fcs = CLOSING_CASES[fcase]
            fside = ('away' if side == 'home' else 'home') if fcs['action'] == '买对方' else side
            fwater = info['away_water'] if fside == 'away' else info['home_water']
            rec['final'].update({'status': 'ready', 'case': fcase, 'case_name': fcs['name'],
                                 'verdict': fcs['action'], 'side': fside,
                                 'line': info['line'], 'buy_water': round(fwater, 2),
                                 'lead_hours': info['lead_hours']})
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
        if info and info['lead_hours'] < max((float(r.get('lead_hours') or 999)) - 2, 0):
            buy_late = info['home_water'] if side == 'home' else info['away_water']
            other_late = info['away_water'] if side == 'home' else info['home_water']
            alive = buy_late < other_late - 1e-9 and abs(info['spread']) >= 0.20 - 1e-9
            team = rec['home'] if side == 'home' else rec['away']
            move = ('升盘' if abs(info['line']) > abs(line) + 1e-9
                    else '降盘' if abs(info['line']) < abs(line) - 1e-9 else '不变')
            water_move = ('升' if buy_late > rec['buy_water'] + 1e-9
                          else '降' if buy_late < rec['buy_water'] - 1e-9 else '不变')
            case = closing_case(buy_is_giver, line, info['line'], buy_late, other_late)
            cs = CLOSING_CASES[case]
            line_txt = f"{('客让' if line>0 else '主让')} {abs(line):.2f}→{('客让' if info['line']>0 else '主让')} {abs(info['line']):.2f}"
            water_txt = '；水位翻高水' if buy_late > other_late + 1e-9 else '；仍低水'
            rec['late'] = {
                'lead_hours': info['lead_hours'], 'line': info['line'],
                'spread': info['spread'], 'buy_water': round(buy_late, 2),
                'alive': alive,
                'hist_rate': LATE_BACKTEST['alive' if alive else 'dead']['rate'],
                'move': move, 'water_move': water_move,
                'case': case, 'case_name': cs['name'],
                'verdict': cs['action'], 'verdict_hist': cs['hist'],
                'plain': (f"临场提示：{team} {move}（{line_txt}），赔率 {rec['buy_water']:.2f}→{buy_late:.2f}"
                          f"（{water_move}{water_txt}）→ 建议：{cs['action']}"
                          f"（{cs['name']}，历史 {cs['hist']}%，{cs['n']} 场）"),
            }
        items.append(rec)

    # 自检：买的一边水位必须严格更低，否则直接失败，不产出坏数据
    for it in items:
        if not it['buy_water'] < it['other_water']:
            raise SystemExit(f"方向自检失败：{it['home']} vs {it['away']}")

    items.sort(key=lambda x: x['kickoff'])
    return {
        'version': 'asian-water-v1',
        'lo': 0.20, 'hi': 0.40,
        'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'stats': {'total': len(rows), 'recommended': len(items), 'watch_only': len(watch)},
        'backtest': BACKTEST,
        'late_backtest': LATE_BACKTEST,
        'closing_backtest': {k: dict(v) for k, v in CLOSING_PLAN.items()},
        'closing_playbook': CLOSING_PLAYBOOK,
        'closing_cases': CLOSING_CASES,
        'final_rule': FINAL_RULE,
        'items': items,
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
    print(f"✓ {out}  总{s['total']}场 / 推荐{s['recommended']}条 / 观察{s['watch_only']}场")


if __name__ == '__main__':
    main()
