"""ELO 引擎（生产用）：从历史与当季比分算各队当前评分，供推荐门槛使用。

口径（与回测脚本完全一致）：
  · 每联赛独立池、初始 1500、K=20、季初 R = 0.65R + 0.35*1500、升班马 1500
  · 1516~1819 只作预热，统计口径从 1920 起
  · 只用「本场之前」已结束的比赛；未开赛场次取当前评分即赛前评分

对外接口：
  refresh()                        重算并落盘 data/elo_shadow_state.json
  ratings()                        读当前评分 {div: {en_team: elo}}
  diff(div, home_cn, away_cn)      返回 (home_elo, away_elo) 或 None
  buy_diff(div, home_cn, away_cn, buy_side)  买入方视角 ELO 差 = sgn*(home-away)
"""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime

EPS = 1e-9
K = 20.0
SEASON_REGRESSION = 0.65
BASE = 1500.0

ROOT = os.path.dirname(os.path.abspath(__file__))
OLD = os.path.join(ROOT, 'data', 'research', 'cache-old-seasons')
CUR = os.path.join(ROOT, 'data', 'research', 'cache-current')
STATE = os.path.join(ROOT, 'data', 'elo_shadow_state.json')
TMAP = os.path.join(ROOT, '球队中英对照.json')

OLD_SEASONS = ['1516', '1617', '1718', '1819', '1920', '2021', '2122', '2223', '2324', '2425', '2526']
DIVS = ['E0', 'E1', 'SP1', 'SP2', 'I1', 'I2', 'D1', 'D2', 'F1', 'F2', 'N1', 'P1', 'B1', 'SC0', 'G1']

_RATINGS = None
_TMAP = None


def _pdate(s: str):
    for f in ('%d/%m/%Y', '%d/%m/%y', '%Y-%m-%d'):
        try:
            return datetime.strptime((s or '').strip(), f).date()
        except (ValueError, TypeError):
            pass
    return None


def _load(folder: str, season: str, div: str):
    fp = os.path.join(folder, 'mmz4281_%s_%s.csv' % (season, div))
    if not os.path.exists(fp):
        return []
    rows = []
    with open(fp, encoding='utf-8-sig') as f:
        for g in csv.DictReader(f):
            dd = _pdate(g.get('Date', ''))
            if not dd:
                continue
            try:
                hg, ag = int(g['FTHG']), int(g['FTAG'])
            except (TypeError, ValueError, KeyError):
                hg = ag = None
            rows.append((dd, g.get('Time') or '', (g.get('HomeTeam') or '').strip(),
                         (g.get('AwayTeam') or '').strip(), hg, ag))
    rows.sort(key=lambda x: (x[0], x[1]))
    return rows


def compute() -> dict:
    """顺序推演全部赛季，返回 {div: {team: elo}} 的当前评分。"""
    pool = {d: {} for d in DIVS}
    for season in OLD_SEASONS:
        for div in DIVS:
            p = pool[div]
            for t in list(p):
                p[t] = SEASON_REGRESSION * p[t] + (1 - SEASON_REGRESSION) * BASE
            for _dd, _tm, h, a, hg, ag in _load(OLD, season, div):
                rh, ra = p.get(h, BASE), p.get(a, BASE)
                if hg is None:
                    continue
                exp_h = 1.0 / (1.0 + 10 ** (-(rh - ra) / 400.0))
                sc = 1.0 if hg > ag else (0.0 if hg < ag else 0.5)
                p[h] = rh + K * (sc - exp_h)
                p[a] = ra + K * ((1 - sc) - (1 - exp_h))
    # 当季：季初回归 + 已结束比赛推演
    for div in DIVS:
        p = pool[div]
        for t in list(p):
            p[t] = SEASON_REGRESSION * p[t] + (1 - SEASON_REGRESSION) * BASE
        for _dd, _tm, h, a, hg, ag in _load(CUR, '2627', div):
            rh, ra = p.get(h, BASE), p.get(a, BASE)
            if hg is None:
                continue
            exp_h = 1.0 / (1.0 + 10 ** (-(rh - ra) / 400.0))
            sc = 1.0 if hg > ag else (0.0 if hg < ag else 0.5)
            p[h] = rh + K * (sc - exp_h)
            p[a] = ra + K * ((1 - sc) - (1 - exp_h))
    return {d: {t: round(r, 2) for t, r in v.items()} for d, v in pool.items() if v}


def refresh(write: bool = True) -> dict:
    """重算当前评分并落盘，返回 {div: {team: elo}}。"""
    global _RATINGS
    data = compute()
    _RATINGS = data
    if write:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        payload = {'updated': datetime.now().astimezone().isoformat(timespec='seconds'),
                   'k': K, 'regression': SEASON_REGRESSION, 'ratings': data}
        tmp = STATE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, STATE)
    return data


def ratings() -> dict:
    global _RATINGS
    if _RATINGS is not None:
        return _RATINGS
    if os.path.exists(STATE):
        try:
            with open(STATE, encoding='utf-8') as f:
                _RATINGS = json.load(f).get('ratings') or {}
            return _RATINGS
        except (ValueError, OSError):
            pass
    _RATINGS = compute()
    return _RATINGS


def team_map() -> dict:
    global _TMAP
    if _TMAP is None:
        try:
            with open(TMAP, encoding='utf-8') as f:
                _TMAP = json.load(f)
        except (ValueError, OSError):
            _TMAP = {}
    return _TMAP


def diff(div: str, home_cn: str, away_cn: str):
    """返回 (home_elo, away_elo)；队名映射或评分缺失返回 None。"""
    tm = team_map()
    he, ae = tm.get((home_cn or '').strip()), tm.get((away_cn or '').strip())
    if not he or not ae:
        return None
    pool = ratings().get(div) or {}
    if he not in pool or ae not in pool:
        return None
    return float(pool[he]), float(pool[ae])


def buy_diff(div: str, home_cn: str, away_cn: str, buy_side: str):
    """买入方视角 ELO 差 = sgn*(home − away)，买客队时取相反数。缺数据返回 None。"""
    d = diff(div, home_cn, away_cn)
    if d is None:
        return None
    sgn = -1.0 if buy_side == 'away' else 1.0
    return round(sgn * (d[0] - d[1]), 1)


def away_diff(div: str, home_cn: str, away_cn: str):
    """客队视角 ELO 差 = away − home（收盘临场线用）。缺数据返回 None。"""
    d = diff(div, home_cn, away_cn)
    if d is None:
        return None
    return round(d[1] - d[0], 1)


if __name__ == '__main__':
    r = refresh()
    n = sum(len(v) for v in r.values())
    print('ELO 已刷新：%d 个联赛 / %d 支球队 → %s' % (len(r), n, STATE))
