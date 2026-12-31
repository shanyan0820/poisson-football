"""把 locked_open.csv 的推荐标记按现行口径重判（换规则时一次性用；日常由 fetch_yapan 自动判定）。

现行口径（2027-01-01 起，线1）：
  15 联赛 + 初盘水差 ≥0.20 买低水方 + 盘口一刀不剔 + 买入方 ELO 比对手低 30 分以上
只改这几列：in_base / pick_side / pass_line_rule / rule_no / final / elo_diff。
休息天数、初盘盘口、快照时间等原样不动。

用法：python3 rejudge_pool.py            # 就地改写 locked_open.csv
"""
import csv
from pathlib import Path

import elo_engine
from base_pool_rules import cell_code, LINE1_ELO_MAX, LEAGUE_ALLOWED

ROOT = Path(__file__).resolve().parent
LOCK = ROOT / 'locked_open.csv'


def main() -> None:
    with LOCK.open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit('locked_open.csv 为空')
    fields = list(rows[0].keys())
    if 'elo_diff' not in fields:
        fields.append('elo_diff')

    elo_engine.refresh()
    stat = {'in': 0, 'final': 0, 'watch': 0, 'no_line': 0, 'elo': 0}
    for r in rows:
        try:
            line = float(r.get('pin_open_line') or 0)
            h = float(r.get('pin_open_h') or 0)
            a = float(r.get('pin_open_a') or 0)
        except (TypeError, ValueError):
            line = h = a = 0
        code = cell_code(line, h, a) if r.get('Div') in LEAGUE_ALLOWED else None
        side = ('HOME' if h < a else 'AWAY') if code else ''
        ed = (elo_engine.buy_diff(r['Div'], r['HomeTeam'], r['AwayTeam'],
                                  'home' if side == 'HOME' else 'away')
              if side else None)
        r['elo_diff'] = '' if ed is None else ed
        if code is None:
            r['in_base'], r['pick_side'], r['pass_line_rule'] = '0', '', '0'
            r['rule_no'], r['final'] = '', '0'
            stat['no_line'] += 1
            continue
        stat['in'] += 1
        r['in_base'] = r['pass_line_rule'] = '1'
        r['rule_no'] = code
        if r.get('watch_only') == '1':
            r['pick_side'] = ''
            r['final'] = '0'
            stat['watch'] += 1
            continue
        r['pick_side'] = side
        if ed is None or ed > LINE1_ELO_MAX + 1e-9:
            r['final'] = '0'
            stat['elo'] += 1
        else:
            r['final'] = '1'
            stat['final'] += 1

    with LOCK.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)
    print(f'重判完成：共 {len(rows)} 场 | 入池 {stat["in"]} | 可用 {stat["final"]}'
          f' | 观察不推 {stat["watch"]} | ELO 未过 {stat["elo"]} | 不入池 {stat["no_line"]}')
    for r in rows:
        if r['final'] == '1':
            print(f"  {r['Div']} {r['Date']} {r['Time']} {r['HomeTeam']}vs{r['AwayTeam']}"
                  f" 让{abs(float(r['pin_open_line'])):.2f} 水差{abs(float(r['pin_open_h'])-float(r['pin_open_a'])):.2f}"
                  f" {r['pick_side']} ELO{float(r['elo_diff']):+.0f} {r['rule_no']}")


if __name__ == '__main__':
    main()
