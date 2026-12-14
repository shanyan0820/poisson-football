"""常驻调度：盯着开球前 20 分钟（首采）与开球前 8 分钟（复核）两个采集点，到点就跑 final_scan.sh。

每场最多采两次：首采建立收盘观测，复核用更贴开赛的盘口覆盖，feed 取最晚一次。
进程若被云主机回收，重开即可（每日 15:00 的全量发布仍会兜底出推荐清单）。
"""
import json
import subprocess
import time
from pathlib import Path
from datetime import datetime, timedelta

import final_scan


def seconds_to_next(now: datetime) -> float:
    """离下一次采集点还有几秒：首采 T-22、复核 T-8.5，最多睡 60 秒以保证准点。"""
    obs = final_scan.last_lead()
    waits = []
    for m in final_scan.kickoffs():
        lead_min = (m['ko'] - now).total_seconds() / 60
        got = obs.get(m['match_id'])
        if lead_min < final_scan.STOP_LEAD:
            continue
        target = final_scan.FIRST_LEAD + 2 if (got is None or got > final_scan.FIRST_LEAD + 2) else final_scan.REFRESH_LEAD + 1
        waits.append(lead_min - target)
    waits = [w * 60 for w in waits if w > 0]
    if not waits:
        return 60
    return max(10, min(60, min(waits)))


def heartbeat(state: str = 'alive') -> None:
    boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip() if Path('/proc/sys/kernel/random/boot_id').exists() else 'unknown'
    Path('final_daemon.heartbeat').write_text(json.dumps({
        'at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'boot_id': boot_id,
        'pid': __import__('os').getpid(), 'state': state,
    }, ensure_ascii=False), encoding='utf-8')


def main() -> None:
    print(f"最终推荐调度启动 {datetime.now():%Y-%m-%d %H:%M}", flush=True)
    heartbeat('start')
    while True:
        now = datetime.now()
        if final_scan.due(now):
            for m in final_scan.due(now):
                print(f"到点：{m['home']}vs{m['away']} 开球 {m['ko']:%m-%d %H:%M}", flush=True)
            subprocess.run(['bash', 'final_scan.sh'], check=False)
        heartbeat('alive')
        time.sleep(seconds_to_next(datetime.now()))


if __name__ == '__main__':
    main()
