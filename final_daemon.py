"""常驻调度：一直盯着"开球前 1 小时"这个采集点，到点就跑 final_scan.sh。

每场推荐只有一次采集机会；跑完脚本后该场会被 written 进 yapan_log.csv（lead≈1），
下一轮判定时自动跳过，不会重复采集。进程若被云主机回收，重开即可（DAILY 12:00 的
全量发布仍会兜底出推荐清单）。
"""
import subprocess
import time
from datetime import datetime, timedelta

import final_scan


def seconds_to_next(now: datetime) -> float:
    got = final_scan.captured()
    upcoming = [m['ko'] - final_scan.PRE - now for m in final_scan.kickoffs()
                if m['match_id'] not in got and (m['ko'] - final_scan.PRE - now).total_seconds() > -3000]
    waits = [x.total_seconds() for x in upcoming if x.total_seconds() > 0]
    if not waits:
        return 600
    return max(60, min(600, min(waits)))


def main() -> None:
    print(f"最终推荐调度启动 {datetime.now():%Y-%m-%d %H:%M}", flush=True)
    while True:
        now = datetime.now()
        if final_scan.due(now):
            for m in final_scan.due(now):
                print(f"到点：{m['home']}vs{m['away']} 开球 {m['ko']:%m-%d %H:%M}", flush=True)
            subprocess.run(['bash', 'final_scan.sh'], check=False)
        time.sleep(seconds_to_next(datetime.now()))


if __name__ == '__main__':
    main()
