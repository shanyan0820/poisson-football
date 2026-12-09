"""开赛前 1 小时采集：只采"已推荐且已到点"的场次，然后增量重算并发布。

判定规则：
  · 开球前一小时（T-60 分钟）为采集点；错过 50 分钟以上视为本轮已过期，不再补采。
  · 某场若日志里已有 lead_hours ≤ 1.5 的观测，视为已拿到最终盘，不重复采集。
"""
import csv
import sys
from datetime import datetime, timedelta
from pathlib import Path

LOCK = Path('locked_open.csv')
LOG = Path('yapan_log.csv')
WINDOW_LATE = timedelta(minutes=50)   # 到点后最多补采 50 分钟
PRE = timedelta(minutes=60)           # 采集点 = 开球前 60 分钟


def kickoffs():
    out = []
    if not LOCK.exists():
        return out
    for r in csv.DictReader(LOCK.open(encoding='utf-8-sig')):
        if r.get('final') != '1' or r.get('watch_only') == '1':
            continue
        try:
            ko = datetime.strptime(f"{r['Date']} {r['Time']}", '%Y-%m-%d %H:%M')
        except (ValueError, KeyError):
            continue
        out.append({'match_id': r['match_id'], 'date': r['Date'], 'ko': ko,
                    'home': r['HomeTeam'], 'away': r['AwayTeam']})
    return out


def captured():
    got = set()
    if not LOG.exists():
        return got
    for r in csv.DictReader(LOG.open(encoding='utf-8-sig')):
        try:
            if float(r['lead_hours']) <= 1.5:
                got.add(r['match_id'])
        except (ValueError, KeyError):
            continue
    return got


def due(now=None):
    now = now or datetime.now()
    got = captured()
    return [m for m in kickoffs()
            if m['match_id'] not in got and PRE * 0 - PRE <= (m['ko'] - PRE) - now <= WINDOW_LATE]


def main() -> int:
    now = datetime.now()
    items = due(now)
    if not items:
        print(f"[{now:%Y-%m-%d %H:%M}] 无到点场次，跳过。")
        return 3
    dates = sorted({m['date'] for m in items})
    print(f"[{now:%Y-%m-%d %H:%M}] 最终采集 {len(items)} 场：" +
          "、".join(f"{m['home']}vs{m['away']}({m['ko']:%H:%M})" for m in items))
    Path('/tmp/final_scan_dates').write_text(','.join(dates), encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
