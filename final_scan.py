"""临场采集：把采集点压到开赛前 20 分钟，并在开赛前 8 分钟再复核一次。

判定规则：
  · 第一次采集点 T-20 分钟（lead ≤ 22 分钟即可采，留给调度抖动）；
  · 第二次复核点 T-8 分钟（lead ≤ 8.5 分钟），用更贴开赛的盘口覆盖上一次观测；
  · 开赛前 2 分钟内不再采（来不及发布）；同一采集点不重复采。
"""
import csv
import sys
from datetime import datetime, timedelta
from pathlib import Path

LOCK = Path('locked_open.csv')
LOG = Path('yapan_log.csv')
FIRST_LEAD = 22.0    # 首采：开球前 22 分钟以内
REFRESH_LEAD = 8.5   # 复核：开球前 8.5 分钟以内
STOP_LEAD = 2.0      # 开球前 2 分钟内不再采
PRE = timedelta(minutes=20)   # 展示口径：临场点 = 开球前 20 分钟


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


def last_lead():
    """每场已采到的最近一次观测（最贴近开赛的 lead，单位分钟）。"""
    got = {}
    if not LOG.exists():
        return got
    for r in csv.DictReader(LOG.open(encoding='utf-8-sig')):
        try:
            lead = float(r['lead_hours']) * 60
        except (ValueError, KeyError):
            continue
        mid = r.get('match_id') or ''
        if not mid:
            continue
        if mid not in got or lead < got[mid]:
            got[mid] = lead
    return got


def captured():
    return {k for k, lead in last_lead().items() if lead <= REFRESH_LEAD + 1.0}


def need_scan(lead_min, obs_min):
    """lead_min：距开赛分钟；obs_min：已有观测距开赛分钟（None 表示没采过）。"""
    if lead_min < STOP_LEAD:
        return False
    if obs_min is None or obs_min > FIRST_LEAD + 2:
        return lead_min <= FIRST_LEAD + 2
    if obs_min > REFRESH_LEAD + 1:
        return lead_min <= REFRESH_LEAD + 1
    return False


def due(now=None):
    now = now or datetime.now()
    obs = last_lead()
    out = []
    for m in kickoffs():
        lead_min = (m['ko'] - now).total_seconds() / 60
        if need_scan(lead_min, obs.get(m['match_id'])):
            out.append(m)
    return out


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
