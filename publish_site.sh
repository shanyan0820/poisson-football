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
# 确保临场采集调度（系统 cron，每分钟一次）存活；云主机回收后这里自动重建
bash ensure_scheduler.sh || echo "⚠ 临场调度未就绪，本轮仍需人工检查 cron"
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
cp "$ROOT/locked_open.csv" "$ROOT/yapan_log.csv" "$ROOT/base_pool_rules.py" "$ROOT/test_base_pool_rules.py" "$ROOT/elo_engine.py" "$ROOT/rejudge_pool.py" "$REPO/"
mkdir -p "$REPO/data" && cp "$ROOT/data/elo_shadow_state.json" "$REPO/data/"
cp "$ROOT/index.html" "$ROOT/predictions.html" "$ROOT/prediction_pipeline.py" "$ROOT/fetch_yapan.py" "$ROOT/test_two_step_rules.py" "$ROOT/test_prediction_pipeline.py" "$ROOT/build_asian_water_feed.py" "$ROOT/build_team_aliases.py" "$ROOT/build_asian_water_results.py" "$ROOT/asian_water_rules.py" "$ROOT/two_step_rules.py" "$ROOT/base_pool_rules.py" "$ROOT/test_base_pool_rules.py" "$ROOT/test_asian_water_results.py" "$ROOT/test_asian_rule_single_source.py" "$ROOT/球队中英对照.json" "$ROOT/team_alias_overrides.json" "$REPO/"
python3 build_team_aliases.py
python3 build_asian_water_feed.py --lock locked_open.csv --log yapan_log.csv --out data/asian_water.json
python3 build_asian_water_results.py

# 发布前硬校验：区间、低水方向、土超观察不推。
python3 - <<'PY'
import json
from pathlib import Path
d = json.loads(Path('data/asian_water.json').read_text(encoding='utf-8'))
from base_pool_rules import CLOSE_VERSION, INST_VERSION
assert d['rule_set'].startswith('base-pool-v5')
assert d.get('close_version') == CLOSE_VERSION
assert d['stats']['recommended'] == len(d['items'])
assert all(x['buy_water'] < x['other_water'] for x in d['items'])
# v5：星级只有 3/4/5 三档（R4 命中已在 tier_of 内判 0、不进 items），不再设 ELO 单门槛
assert all(x['stars'] in (3, 4, 5) for x in d['items'])
assert all(x['elo_diff'] is not None for x in d['items'])
assert all(x['league'] != 'T1' for x in d['items'])
assert all(x['side'] in ('home', 'away') for x in d['items'])
assert not d.get('late_items')
for x in d['items']:
    f = x.get('final') or {}
    assert f.get('status') == 'ready'
    assert f.get('tier') == 'buy'
    assert f.get('settle') in ('close', 'inst15')
    assert f.get('side') == x['side']
    assert f.get('home_water') is not None and f.get('away_water') is not None
    assert f.get('buy_water') is not None and f.get('other_water') is not None
    want = f['home_water'] if f['side'] == 'home' else f['away_water']
    assert abs(float(f['buy_water']) - float(want)) < 0.0051
    assert x.get('inst') is not None and x['inst'].get('at')
    if f['settle'] == 'inst15':
        assert f.get('close_version') == INST_VERSION
    else:
        assert f.get('close_version') == CLOSE_VERSION
r = json.loads(Path('data/asian_water_results.json').read_text(encoding='utf-8'))
assert r['summary']['recommended'] == len(r['items'])
assert len({x['key'] for x in r['items']}) == len(r['items'])
assert all(x['league'] != 'T1' and x['buy_water'] < x['other_water'] for x in r['items'])
assert r['close_basis']['version'] == CLOSE_VERSION
assert all(x.get('close_version') in (CLOSE_VERSION, INST_VERSION)
           for x in r['close_basis']['items'])
assert all(x.get('close_side') in ('home', 'away') for x in r['close_basis']['items'])
assert all(x.get('close_direction') in ('same', 'reverse')
           for x in r['close_basis']['items'] if x.get('close_tier') == 'buy')
ib = r.get('inst15_basis') or {}
assert ib.get('version') == INST_VERSION
assert ib['summary']['n'] == len(ib.get('items') or [])
assert all(x.get('close_version') == INST_VERSION and x.get('close_tier') == 'buy'
           and x.get('close_result') for x in ib.get('items') or [])
print('发布校验通过：', d['stats'], r['summary'])
PY

git config user.name 'doubao-auto-publisher'
git config user.email 'doubao-auto-publisher@users.noreply.github.com'
git add publish_site.sh data/asian_water.json data/asian_water_results.json data/elo_shadow_state.json elo_engine.py rejudge_pool.py data/team_aliases.json locked_open.csv yapan_log.csv index.html predictions.html prediction_pipeline.py .github/workflows/deploy-pages.yml fetch_yapan.py test_two_step_rules.py build_team_aliases.py team_alias_overrides.json build_asian_water_feed.py build_asian_water_results.py asian_water_rules.py two_step_rules.py base_pool_rules.py test_base_pool_rules.py 球队中英对照.json test_prediction_pipeline.py test_asian_water_results.py test_asian_rule_single_source.py
if git diff --cached --quiet; then
  echo "数据没有变化，无需提交。"
  exit 0
fi

git commit -m "Update Pinnacle opening-water recommendations"
GIT_ASKPASS=/home/user/.doubao/agent_mode/workspace/.secrets/github_askpass.sh GIT_TERMINAL_PROMPT=0 git push origin main
echo "===== $(date '+%F %T %Z') 推送完成，GitHub Actions将自动更新网站 ====="
