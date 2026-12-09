"""检查最终采集调度是否还活着：心跳超过 20 分钟没更新，或 boot_id 变了（云主机重启过），就报警。"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

HB = Path('final_daemon.heartbeat')
BOOT = Path('/proc/sys/kernel/random/boot_id')


def check(now=None) -> dict:
    now = now or datetime.now()
    if not HB.exists():
        return {'ok': False, 'reason': '从未写过心跳（调度可能没启动过）'}
    try:
        hb = json.loads(HB.read_text(encoding='utf-8'))
        at = datetime.strptime(hb['at'], '%Y-%m-%d %H:%M:%S')
    except (ValueError, KeyError, json.JSONDecodeError):
        return {'ok': False, 'reason': '心跳文件损坏'}
    boot = BOOT.read_text().strip() if BOOT.exists() else 'unknown'
    if hb.get('boot_id') != boot:
        return {'ok': False, 'reason': f'云主机已重启（boot_id 变了），上次心跳 {hb["at"]}'}
    gap = (now - at).total_seconds() / 60
    if gap > 20:
        return {'ok': False, 'reason': f'心跳中断 {gap:.0f} 分钟，上次 {hb["at"]}'}
    return {'ok': True, 'reason': f'正常，上次心跳 {gap:.1f} 分钟前', 'pid': hb.get('pid')}


if __name__ == '__main__':
    r = check()
    print(('✓ ' if r['ok'] else '⚠ ') + r['reason'])
    sys.exit(0 if r['ok'] else 1)
