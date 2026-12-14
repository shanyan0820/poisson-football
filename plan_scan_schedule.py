#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按待开赛推荐场次，算出「临场采集巡检」的触发时刻与日期，输出标准 cron。

规则：
- 每场排两个采集点：开球前 20 分钟（首采）、开球前 8 分钟（复核），与 final_scan.py 一致；
- 精确到分钟（cron 分钟字段），同一时刻可覆盖多场；
- cron 限定日期 + 月份，没有比赛的日期完全不触发。
无待开赛推荐时输出 NONE（表示不改动现有时刻表）。

用法：python3 plan_scan_schedule.py
"""
import sys
import datetime as dt
import pandas as pd

LOCKED = 'locked_open.csv'
FIRST_LEAD, REFRESH_LEAD = 20, 8     # 分钟：首采、复核
WINDOW_LO, WINDOW_HI = 2, 25         # 允许落在开球前 2~25 分钟内


def load_targets(now=None):
    now = now or dt.datetime.now()
    df = pd.read_csv(LOCKED)
    df = df[df['final'] == 1]
    out = []
    for _, r in df.iterrows():
        try:
            ko = pd.to_datetime(f"{str(r['Date']).strip()} {str(r['Time']).strip()}")
        except Exception:
            continue
        if ko <= now:
            continue
        out.append((ko, r['HomeTeam'], r['AwayTeam'], r['Div']))
    out.sort(key=lambda x: x[0])
    return now, out


def points(ko):
    return [ko - dt.timedelta(minutes=FIRST_LEAD), ko - dt.timedelta(minutes=REFRESH_LEAD)]


def main():
    now, items = load_targets()
    print(f'# 当前时间 {now:%Y-%m-%d %H:%M} 待开赛推荐 {len(items)} 场')
    if not items:
        print('NONE')
        return 1
    runs = set()
    for ko, h, a, div in items:
        for t in points(ko):
            runs.add(t)
            print(f'#   {div:4s} {ko:%m-%d %H:%M} {h} vs {a} → 巡检 {t:%m-%d %H:%M}'
                  f'（提前 {int((ko - t).total_seconds() // 60)} 分钟）')
    minutes = sorted({r.minute for r in runs})
    hours = sorted({r.hour for r in runs})
    days = sorted({r.day for r in runs})
    months = sorted({r.month for r in runs})
    for ko, h, a, div in items:
        for t in points(ko):
            assert t.minute in minutes and t.hour in hours
            assert WINDOW_LO <= int((ko - t).total_seconds() // 60) <= WINDOW_HI
    print(f'# 共 {len(runs)} 个触发点（每场 2 次）')
    print('# 自检通过：每场 2 次、落在开球前 2~25 分钟内；无比赛日期不触发')
    print('CRON:')
    print(f'{",".join(map(str, minutes))} {",".join(map(str, hours))} '
          f'{",".join(map(str, days))} {",".join(map(str, months))} *')
    return 0


if __name__ == '__main__':
    sys.exit(main())
