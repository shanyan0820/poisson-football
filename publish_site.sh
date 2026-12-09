#!/usr/bin/env bash
set -euo pipefail

ROOT="/home/user/Doubao/chats/38418163557338370/poisson-football"
REPO="/home/user/.doubao/agent_mode/workspace/poisson-football-repo"
LOCK_FILE="/tmp/poisson-football-publish.lock"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "另一次发布仍在运行，本次退出，避免重复提交。"
  exit 0
fi
exec > >(tee -a "$ROOT/publish_site.log") 2>&1

echo "===== $(date '+%F %T %Z') 开始采集并发布 ====="
# 云主机中断检查：心跳断档或 boot_id 变化（重启过）必须报警
python3 check_daemon.py || echo "⚠ 最终采集调度异常，详见上方原因；本次会尝试重新拉起。"
# 确保"开赛前1小时"最终采集调度存活（云主机若被回收，这里自动拉起）
if ! pgrep -f final_daemon.py >/dev/null 2>&1; then
  nohup python3 final_daemon.py >> final_daemon.log 2>&1 9>&- &   # 关掉锁 fd，避免常驻进程占住发布锁
  echo "已拉起最终采集调度 final_daemon.py"
fi
cd "$ROOT"
if [ "${SKIP_FETCH:-0}" = "1" ]; then
  echo "（跳过全量采集，沿用本次开赛前采集的日志）"
else
  set +e
  python3 fetch_yapan.py --refresh-rest --days 5
  FETCH_RC=$?
  set -e
  if [ "$FETCH_RC" -ne 0 ]; then
    echo "⚠ 采集部分失败（rc=$FETCH_RC），继续用已有日志发布；失败明细见上方。"
  fi
fi
[[ -s locked_open.csv ]] || { echo "缺少 locked_open.csv，停止发布。"; exit 2; }

cd "$REPO"
git pull --ff-only origin main
cp "$ROOT/locked_open.csv" "$ROOT/yapan_log.csv" "$REPO/"
cp "$ROOT/fetch_yapan.py" "$ROOT/build_asian_water_feed.py" "$ROOT/build_asian_water_results.py" "$ROOT/asian_water_rules.py" "$ROOT/球队中英对照.json" "$REPO/"
python3 build_asian_water_feed.py --lock locked_open.csv --log yapan_log.csv --out data/asian_water.json
python3 build_asian_water_results.py

# 发布前硬校验：区间、低水方向、土超观察不推。
python3 - <<'PY'
import json
from pathlib import Path
d = json.loads(Path('data/asian_water.json').read_text(encoding='utf-8'))
assert d['lo'] == 0.20 and d['hi'] == 0.45
assert d['stats']['recommended'] == len(d['items'])
assert all(x['buy_water'] < x['other_water'] for x in d['items'])
assert all(x['league'] != 'T1' for x in d['items'])
r = json.loads(Path('data/asian_water_results.json').read_text(encoding='utf-8'))
assert r['summary']['recommended'] == len(r['items'])
assert len({x['key'] for x in r['items']}) == len(r['items'])
assert all(x['league'] != 'T1' and x['buy_water'] < x['other_water'] for x in r['items'])
print('发布校验通过：', d['stats'], r['summary'])
PY

git config user.name 'doubao-auto-publisher'
git config user.email 'doubao-auto-publisher@users.noreply.github.com'
git add data/asian_water.json data/asian_water_results.json locked_open.csv yapan_log.csv fetch_yapan.py build_asian_water_feed.py build_asian_water_results.py asian_water_rules.py 球队中英对照.json test_prediction_pipeline.py test_asian_water_results.py test_asian_rule_single_source.py
if git diff --cached --quiet; then
  echo "数据没有变化，无需提交。"
  exit 0
fi

git commit -m "Update Pinnacle opening-water recommendations"
GIT_ASKPASS=/home/user/.doubao/agent_mode/workspace/.secrets/github_askpass.sh GIT_TERMINAL_PROMPT=0 git push origin main
echo "===== $(date '+%F %T %Z') 推送完成，GitHub Actions将自动更新网站 ====="
