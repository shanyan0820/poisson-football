"""懂球帝亚盘采集器 —— 上线定稿版 v1.2（2026-12-15 锁定 15 联赛，土超已剔除）

流程:
  1) /peilv/riqi/{YYYY-MM-DD}   取当天全部比赛（联赛/时间/主客队/match_id）
  2) 只保留回测 16 联赛（LEAGUE_CN，已锁定，不增不减）
  3) /yapan/{match_id}          逐场取 15 家公司初盘+即时，解析出
        · 平博（平*）初盘 / 即时   ← 上线唯一取数口径
        · 全市场平均水位（初盘 / 即时）  ← 仅留档对照，不参与判定
        · 共识盘口（众数）
  4) 全部快照追加写入 yapan_log.csv（只增不改，永不复用旧行）
  5) 从日志派生出 locked_open.csv：每场取最早一次观测（lead 最大）作为初盘锁定版

判定口径（五步，已定稿）:
  步1 只做让球盘（|盘口| > 0）
  步2 水位 = 十进制赔率 − 1；水位差 = 让球方水位 − 受让方水位
  步3 0.20 ≤ |水位差| ≤ 0.45，买低水方   （阈值统一取自 asian_water_rules）
  步4 主队让球 → 盘口不限（0.75 放行）；客队让球 → 盘口 ≥ 0.50
  步5 下注方上一场联赛距今 ≤3 天 → 不做
      （原"剩余轮次 ≤8 不做"已撤销：平博口径实测该过滤砍掉的 1,189 场
        赢盘率 53.3%，净胜 +78.5 单位，属删掉赚钱场次，见 上线锁定_v1.0.md）

用法:
    python3 fetch_yapan.py                 # 抓今天~+4天，写日志并派生锁定表
    python3 fetch_yapan.py --dates 2026-12-07,2026-12-08
    python3 fetch_yapan.py --check         # 只抓 1 场做连通性自检
    python3 fetch_yapan.py --leagues D1,E0 # 只抓指定联赛（调试用）

口径说明:
    水位 = 十进制赔率 − 1（香港盘），与回测 CSV 的 AvgAHH/AvgAHA 同义
    wspread = 让球方水位 − 受让方水位（与 底座_水位差区间.py 一致）
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

# 判定口径的唯一来源：区间上下限、盘口分支、休息天数门槛全部从规则模块取，
# 禁止在本文件里再写一份常量（历史上就是因为抄了两份，改规则时漏改这里）。
from asian_water_rules import (
    EPS as AW_EPS, HI as AW_HI, LO as AW_LO,
    REST_MAX as AW_REST_MAX, line_ok as aw_line_ok,
    STRUCTURE_QUOTA as AW_STRUCTURE_QUOTA, is_structure as aw_is_structure,
)
# 两步法第一步：15 联赛 + 命中 23 条之一 -> 推荐（结算按初盘）
from base_pool_rules import judge as pool_judge, is_giver_low_water, r4_blocked
import elo_engine

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "yapan_log.csv"
LOCK = ROOT / "locked_open.csv"

# 当季赛程（休息天数底稿）。文件名 mmz4281_2627_<div>.csv，football-data 同日更新。
# 冷启动必须靠它：日志里只有未来赛程时，靠日志自建"上一场日期"会让第5步全部空转。
CUR = ROOT / "data/research/cache-current"
FD_URL = "https://www.football-data.co.uk/mmz4281/{season}/{div}.csv"
CUR_SEASON = "2627"

BASE = "https://m.dongqiudi.com"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

# 回测 15 联赛：football-data 代码 -> 懂球帝中文名
# 【已锁定 2026-12-06】不改动。football-data 另有 7 个带亚盘分区
#   E2 英甲、E3 英乙、EC 英议联、SC1 苏冠、SC2 苏甲、SC3 苏乙、P2 葡甲
# 合计 23 个，但新增 7 个 7 季成绩 51.1%（平博口径），显著低于 15 联赛的 54.5%，
# 故上线范围维持 15，不放宽。要扩时改这里并同步重跑回测，不要临场改。
LEAGUE_CN = {
    'E0': '英超', 'E1': '英冠',
    'SP1': '西甲', 'SP2': '西乙',
    'I1': '意甲', 'I2': '意乙',
    'D1': '德甲', 'D2': '德乙',
    'F1': '法甲', 'F2': '法乙',
    'N1': '荷甲', 'P1': '葡超',
    'B1': '比甲', 'SC0': '苏超',
    'G1': '希腊超',
}
VERSION = 'v1.2-20261215-15L'
CN2DIV = {v: k for k, v in LEAGUE_CN.items()}

# 【全部 15 联赛，土超已剔除 2026-12-15】土超不再采集、不再入库、不再出现在任何页面。
# 依据：七季 651 注初盘档 49.60%（3/7，最低季 42.6）、收盘档 42.53%（1/7，最低 33.3），
# 反手反而 57.47%——低水方向系统性反向，与其余 15 联赛不是同一种钱。
WATCH_ONLY = {}


# 中文盘口 -> 主队视角数值（正=主队受让）
LINE_MAP = {
    '平手': 0.0, '平/半': 0.25, '半球': 0.5, '半/一': 0.75,
    '一球': 1.0, '一/球半': 1.25, '球半': 1.5, '球半/两': 1.75,
    '两球': 2.0, '两球/两球半': 2.25, '两球半': 2.5,
    '两球半/三': 2.75, '三球': 3.0, '三球/三球半': 3.25, '三球半': 3.5,
}

LOG_FIELDS = [
    'snapshot_at', 'lead_hours', 'Div', 'league_cn', 'Date', 'Time',
    'match_id', 'HomeTeam', 'AwayTeam',
    # 平博
    'pin_open_line', 'pin_open_h', 'pin_open_a', 'pin_open_spread',
    'pin_live_line', 'pin_live_h', 'pin_live_a', 'pin_live_spread',
    # 全市场
    'n_books', 'modal_open_line', 'avg_open_h', 'avg_open_a', 'avg_open_spread',
    'modal_live_line', 'avg_live_h', 'avg_live_a', 'avg_live_spread',
]

LOCK_FIELDS = LOG_FIELDS + ['pick_side', 'in_base', 'pass_line_rule',
                            'rest_pick', 'pass_rest', 'rest_known', 'watch_only', 'final',
                            'rule_no', 'elo_diff']


# ---------------------------------------------------------------- 抓取

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(path: str, retries: int = 3, timeout: int = 30) -> str:
    """直连抓取（必须绕开代理，否则 403/502）"""
    url = path if path.startswith('http') else BASE + path
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': UA,
                'Referer': BASE + '/',
                'Accept-Language': 'zh-CN,zh;q=0.9',
            })
            return _OPENER.open(req, timeout=timeout).read().decode('utf-8', 'ignore')
        except Exception as e:                      # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"抓取失败 {url}: {last}")


# ---------------------------------------------------------------- 当季赛程底稿

def _fit_date(s: str) -> str:
    """football-data 日期 → YYYY-MM-DD"""
    for f in ('%d/%m/%Y', '%d/%m/%y'):
        try:
            return datetime.strptime(s.strip(), f).strftime('%Y-%m-%d')
        except ValueError:
            pass
    return ''


def refresh_current(divs: list[str], season: str = CUR_SEASON) -> int:
    """下载当季赛程 CSV（休息天数底稿）。返回成功文件数。"""
    CUR.mkdir(parents=True, exist_ok=True)
    ok = 0
    for div in divs:
        url = FD_URL.format(season=season, div=div)
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': UA, 'Referer': 'https://www.football-data.co.uk/'})
            data = _OPENER.open(req, timeout=30).read()
            if len(data) < 500:
                print(f"  ✗ {div} 内容过短({len(data)}B)，跳过")
                continue
            (CUR / f"mmz4281_{season}_{div}.csv").write_bytes(data)
            ok += 1
        except Exception as e:                      # noqa: BLE001
            print(f"  ✗ {div} {e}")
        time.sleep(0.3)
    return ok


def load_team_map() -> dict:
    """懂球帝中文队名 → football-data 英文队名（休息天数对齐用）"""
    p = ROOT / "球队中英对照.json"
    if not p.exists():
        return {}
    try:
        import json
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception:                               # noqa: BLE001
        return {}


def kickoff_uk_date(date_s: str, time_s: str) -> str:
    """北京日期+开球时间 → 英国当地日期（UK = 北京 − 8 小时，冬季口径）。

    赛程底稿（football-data）按英国日历记日期；台账按北京日期记日期。
    算休息天数必须回到同一套日历，否则凌晨场次会把"自己"当成上一场，
    得出"休息 1 天"这种不可能的结论。
    """
    try:
        dt = datetime.strptime(f"{date_s} {time_s}", '%Y-%m-%d %H:%M')
    except (ValueError, TypeError):
        return date_s
    return (dt - timedelta(hours=8)).strftime('%Y-%m-%d')


def seed_team_dates(divs: list[str], season: str = CUR_SEASON) -> dict[tuple[str, str], list[str]]:
    """(联赛, 英文队名) → 该队全部比赛日期（含未来场次）。

    休息天数要按"本场之前最近一场"取，所以这里存的是日期列表而不是单一最大值。
    """
    out: dict[tuple[str, str], list[str]] = {}
    for div in divs:
        p = CUR / f"mmz4281_{season}_{div}.csv"
        if not p.exists():
            continue
        try:
            txt = p.read_text(encoding='utf-8-sig', errors='ignore')
        except OSError:
            continue
        for row in csv.DictReader(io.StringIO(txt)):
            d = _fit_date(row.get('Date', ''))
            if not d:
                continue
            for t in (row.get('HomeTeam', ''), row.get('AwayTeam', '')):
                t = t.strip()
                if not t:
                    continue
                out.setdefault((div, t), []).append(d)
    return out


def seed_team_last(divs: list[str], season: str = CUR_SEASON) -> dict:
    """(联赛, 英文队名) → 当季最后一场比赛日期。用于休息天数冷启动。"""
    out: dict[tuple[str, str], str] = {}
    for div in divs:
        p = CUR / f"mmz4281_{season}_{div}.csv"
        if not p.exists():
            continue
        try:
            txt = p.read_text(encoding='utf-8-sig', errors='ignore')
        except OSError:
            continue
        for row in csv.DictReader(io.StringIO(txt)):
            d = _fit_date(row.get('Date', ''))
            if not d:
                continue
            for t in (row.get('HomeTeam', ''), row.get('AwayTeam', '')):
                t = t.strip()
                if not t:
                    continue
                k = (div, t)
                if d > out.get(k, ''):
                    out[k] = d
    return out



# ---------------------------------------------------------------- 当日目录

ITEM_RE = re.compile(
    r'<div class="odl-vs"[^>]*><i[^>]*>(.*?)</i>(.*?)<span[^>]*>(.*?)</span></div>'
    r'<div class="odl-links"[^>]*>(.*?)</div>', re.S)
YAPAN_ID_RE = re.compile(r'/yapan/(\d+)')


def parse_day(html: str, date_s: str) -> list[dict]:
    """从 /peilv/riqi/{date} 抽出全部比赛"""
    out = []
    for label, teams_html, odds_html, links in ITEM_RE.findall(html):
        m = YAPAN_ID_RE.search(links)
        if not m:
            continue
        label = re.sub(r'<[^>]+>', '', label).strip()
        # "北单248 · 德甲 00:30" / "周日017 · 德甲 00:30" / "亚冠精英 00:00"
        mm = re.match(r'^(.*?)\s+(\d{1,2}:\d{2})$', label)
        if not mm:
            continue
        head, hhmm = mm.group(1), mm.group(2)
        parts = [p.strip() for p in head.split('·')]
        league_field = parts[-1]
        league_cn = re.sub(r'^(北单\d+|周[一二三四五六日]\d+)\s*', '', league_field).strip()
        teams = re.sub(r'<[^>]+>', ' ', teams_html)
        if 'vs' not in teams:
            continue
        home, away = [x.strip() for x in teams.split('vs', 1)]
        odds = [x.strip() for x in re.sub(r'<[^>]+>', '', odds_html).split('/')]
        out.append({
            'date': date_s, 'time': hhmm, 'league_cn': league_cn,
            'home': home, 'away': away, 'match_id': m.group(1),
            'oh': odds[0] if len(odds) > 0 else '',
            'od': odds[1] if len(odds) > 1 else '',
            'oa': odds[2] if len(odds) > 2 else '',
        })
    return out


# ---------------------------------------------------------------- 单场亚盘

def parse_line(s: str) -> float | None:
    s = s.strip()
    recv = s.startswith('受')
    v = LINE_MAP.get(s[1:] if recv else s)
    if v is None:
        return None
    return v if recv else -v


def parse_cell(cell: str) -> tuple[float, float, float] | None:
    m = re.match(r'^\s*([\d.]+)\s+(\S+)\s+([\d.]+)\s*$', cell)
    if not m:
        return None
    line = parse_line(m.group(2))
    if line is None:
        return None
    return line, float(m.group(1)), float(m.group(3))


def spread(c: tuple[float, float, float]) -> float:
    """水位差 = 让球方水位 − 受让方水位（与 底座_水位差区间.py 同符号约定）

    负值 → 让球方水位更低 → 买让球方
    正值 → 受让方水位更低 → 买受让方
    """
    line, h, a = c
    return round((h - a) if line < 0 else (a - h), 4)


def parse_yapan(html: str) -> dict:
    rows = re.findall(r'<tbody[^>]*>(.*?)</tbody>', html, re.S)
    if not rows:
        raise ValueError('未找到亚盘表格')
    books = {}
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', rows[0], re.S):
        tds = re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)
        if len(tds) < 3:
            continue
        name = re.sub(r'<[^>]+>', '', tds[0]).strip()
        o = parse_cell(re.sub(r'<[^>]+>', '', tds[1]))
        lv = parse_cell(re.sub(r'<[^>]+>', '', tds[2]))
        if o and lv:
            books[name] = (o, lv)
    if len(books) < 5:
        raise ValueError(f'公司数过少: {len(books)}')

    def modal(cells):
        cnt = {}
        for c in cells:
            cnt[c[0]] = cnt.get(c[0], 0) + 1
        return max(cnt.items(), key=lambda kv: (kv[1], kv[0]))

    opens = [v[0] for v in books.values()]
    lives = [v[1] for v in books.values()]
    mo, mo_n = modal(opens)
    ml, ml_n = modal(lives)
    at_open = [c for c in opens if c[0] == mo]
    at_live = [c for c in lives if c[0] == ml]

    def avg(cells, idx):
        return round(sum(c[idx] for c in cells) / len(cells), 4)

    pin = next((v for k, v in books.items() if k.startswith('平') and k != '平手'), None)
    res = {
        'n_books': len(books),
        'modal_open_line': mo, 'avg_open_h': avg(at_open, 1), 'avg_open_a': avg(at_open, 2),
        'modal_live_line': ml, 'avg_live_h': avg(at_live, 1), 'avg_live_a': avg(at_live, 2),
        'modal_open_n': mo_n, 'modal_live_n': ml_n,
        'avg_all_open_h': avg(opens, 1), 'avg_all_open_a': avg(opens, 2),
        'avg_all_live_h': avg(lives, 1), 'avg_all_live_a': avg(lives, 2),
    }
    res['avg_open_spread'] = round(
        (res['avg_open_a'] - res['avg_open_h']) if mo < 0 else (res['avg_open_h'] - res['avg_open_a']), 4)
    res['avg_live_spread'] = round(
        (res['avg_live_a'] - res['avg_live_h']) if ml < 0 else (res['avg_live_h'] - res['avg_live_a']), 4)
    if pin:
        res.update({
            'pin_open_line': pin[0][0], 'pin_open_h': pin[0][1], 'pin_open_a': pin[0][2],
            'pin_open_spread': spread(pin[0]),
            'pin_live_line': pin[1][0], 'pin_live_h': pin[1][1], 'pin_live_a': pin[1][2],
            'pin_live_spread': spread(pin[1]),
        })
    return res


# ---------------------------------------------------------------- 主流程

def kickoff(date_s: str, hhmm: str) -> datetime:
    hh, mm = [int(x) for x in hhmm.split(':')]
    return datetime.strptime(date_s, '%Y-%m-%d').replace(hour=hh, minute=mm)


def load_log() -> list[dict]:
    if not LOG.exists():
        return []
    with LOG.open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--dates', default='')
    ap.add_argument('--leagues', default='')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--days', type=int, default=5)
    ap.add_argument('--sleep', type=float, default=0.7)
    ap.add_argument('--near-hours', type=float, default=0,
                    help='只采开球前 N 小时内的场次（0=不限），配合整点运行可实现每场开赛前必采一次')
    ap.add_argument('--only-final', action='store_true',
                    help='只采台账里已推荐（final=1）的场次，用于开赛前 1 小时最终采集')
    ap.add_argument('--lock-scope', action='store_true',
                    help='只采台账里已锁定（任意 final）的场次：线2 临场观察需要每场即时价')
    ap.add_argument('--refresh-rest', action='store_true',
                    help='先下载当季赛程 CSV（休息天数底稿），建议每天跑一次')
    a = ap.parse_args()

    want = set(a.leagues.split(',')) if a.leagues else set(LEAGUE_CN)
    only_ids = set()
    if a.only_final or a.lock_scope:
        import csv as _csv
        lockf = Path('locked_open.csv')
        if lockf.exists():
            for r in _csv.DictReader(lockf.open(encoding='utf-8-sig')):
                if a.lock_scope:
                    if r.get('watch_only') != '1' and r.get('match_id'):
                        only_ids.add(r['match_id'])
                elif r.get('final') == '1' and r.get('watch_only') != '1' and r.get('match_id'):
                    only_ids.add(r['match_id'])
        print(f"  仅采集锁定场次 {len(only_ids)} 场")

    if a.refresh_rest:
        print(f"刷新当季赛程底稿 {CUR_SEASON} …")
        n = refresh_current(sorted(want))
        print(f"  ✓ {n}/{len(want)} 个联赛")

    if a.check:
        html = get('/yapan/54494674')
        d = parse_yapan(html)
        print("连通性自检 ✓  公司数", d['n_books'])
        print(f"  平博初盘 {d.get('pin_open_line'):+.2f} {d.get('pin_open_h')}/{d.get('pin_open_a')} 差{d.get('pin_open_spread'):+.2f}")
        print(f"  平博即时 {d.get('pin_live_line'):+.2f} {d.get('pin_live_h')}/{d.get('pin_live_a')} 差{d.get('pin_live_spread'):+.2f}")
        print(f"  市场初盘 共识{d['modal_open_line']:+.2f} 均水{d['avg_open_h']}/{d['avg_open_a']} 差{d['avg_open_spread']:+.2f}")
        return 0

    now = datetime.now()
    if a.dates:
        dates = [x.strip() for x in a.dates.split(',')]
    else:
        dates = [(now + timedelta(days=i)).strftime('%Y-%m-%d') for i in range(a.days)]

    log = load_log()
    last_seen = {}
    for r in log:
        try:
            stamp = datetime.strptime(r['snapshot_at'], '%Y-%m-%d %H:%M')
        except (ValueError, KeyError):
            continue
        last_seen[r['match_id']] = max(last_seen.get(r['match_id']) or stamp, stamp)
    # 去重窗口：10 分钟内已采过的不重采。
    # 不能用 1 小时——T-20 与 T-8 两个窗口相距仅 12 分钟，1 小时窗口会把复核乃至首采整段吞掉。
    seen = set()
    for k, v in last_seen.items():
        if (now - v).total_seconds() < 600:
            seen.add(k)
    new_rows, errors = [], []
    day_stat = []

    for d in dates:
        try:
            html = get(f'/peilv/riqi/{d}')
        except Exception as e:                      # noqa: BLE001
            errors.append(f'{d} 目录抓取失败: {e}')
            continue
        games = parse_day(html, d)
        mine = [g for g in games if CN2DIV.get(g['league_cn']) in want]
        if only_ids:
            mine = [g for g in mine if g['match_id'] in only_ids]
        day_stat.append((d, len(games), len(mine)))
        unknown = sorted({g['league_cn'] for g in games} - set(CN2DIV))
        print(f"[{d}] 全部 {len(games)} 场 / 回测联赛 {len(mine)} 场")
        if unknown:
            print(f"    未登记联赛: {'、'.join(unknown[:12])}")

        for g in mine:
            div = CN2DIV[g['league_cn']]
            if g['match_id'] in seen:
                continue
            ko = kickoff(d, g['time'])
            lead = (ko - now).total_seconds() / 3600
            if lead < 0:
                continue
            if a.near_hours and lead > a.near_hours:
                continue
            try:
                y = parse_yapan(get(f"/yapan/{g['match_id']}"))
            except Exception as e:                  # noqa: BLE001
                errors.append(f"{g['home']} vs {g['away']} ({g['match_id']}): {e}")
                continue
            row = {
                'snapshot_at': now.strftime('%Y-%m-%d %H:%M'),
                'lead_hours': round(lead, 1), 'Div': div, 'league_cn': g['league_cn'],
                'Date': d, 'Time': g['time'], 'match_id': g['match_id'],
                'HomeTeam': g['home'], 'AwayTeam': g['away'],
            }
            for k in ('pin_open_line', 'pin_open_h', 'pin_open_a', 'pin_open_spread',
                      'pin_live_line', 'pin_live_h', 'pin_live_a', 'pin_live_spread',
                      'n_books', 'modal_open_line', 'avg_open_h', 'avg_open_a', 'avg_open_spread',
                      'modal_live_line', 'avg_live_h', 'avg_live_a', 'avg_live_spread'):
                row[k] = y.get(k, '')
            new_rows.append(row)
            seen.add(g['match_id'])   # 同一轮内跨日期去重：日期目录可能把邻近场次重复列出
            time.sleep(a.sleep)

    if new_rows:
        exists = LOG.exists()
        with LOG.open('a' if exists else 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=LOG_FIELDS, extrasaction='ignore')
            if not exists:
                w.writeheader()
            w.writerows(new_rows)
        print(f"\n✓ 新增快照 {len(new_rows)} 条 → {LOG.name}")

    # ---- 派生锁定表：初盘是定值，取最早一次观测（lead 最大）作为锁定版本
    if LOG.exists():
        allrows = load_log()
        # 同一场次可能被"按日期目录"抓到不同日期下（脏行），先用多数票定真实日期，
        # 再在该日期内取最早一次观测（lead 最大）作为初盘锁定版本
        by_mid: dict[str, list[dict]] = {}
        for r in allrows:
            try:
                float(r['lead_hours'])
            except (ValueError, TypeError):
                continue
            by_mid.setdefault(r['match_id'], []).append(r)
        best: dict[str, dict] = {}
        for mid, rs in by_mid.items():
            vote: dict[str, int] = {}
            for r in rs:
                vote[r['Date']] = vote.get(r['Date'], 0) + 1
            real_date = sorted(vote.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            same = [r for r in rs if r['Date'] == real_date]
            pick = max(same, key=lambda r: float(r['lead_hours']))
            best[mid] = {**pick, '_lead': float(pick['lead_hours'])}

        # 休息天数：两个来源合并取"更近的那一场"
        #   a) 当季赛程 CSV（data/research/cache-current）——冷启动主力，覆盖全联赛全轮次
        #   b) 本日志里已开赛的比赛——补 CSV 尚未更新的最近几轮
        # 只覆盖 16 联赛、纯联赛场次，与回测 rest_h/rest_a 同口径
        today = datetime.now().strftime('%Y-%m-%d')
        divs_used = sorted({r['Div'] for r in allrows})
        zh2en = load_team_map()
        team_dates: dict[tuple[str, str], list[str]] = seed_team_dates(divs_used)
        n_seed = len(team_dates)
        for r in allrows:
            if r['Date'] >= today:
                continue
            for t in (r['HomeTeam'], r['AwayTeam']):
                e = zh2en.get(t.strip())
                if not e:
                    continue
                team_dates.setdefault((r['Div'], e), []).append(
                    kickoff_uk_date(r['Date'], r.get('Time', '')))
        for k in team_dates:
            team_dates[k] = sorted(set(team_dates[k]))
        if n_seed == 0:
            print("  ⚠ 当季赛程底稿为空（data/research/cache-current），"
                  "第5步休息过滤将退化为空转，请先 --refresh-rest")

        def rest_days(div: str, team: str, date_s: str, time_s: str = '') -> float | None:
            """取该队在"本场之前"最近的一场（不能用全赛季最后一场，
            否则补算已结束的场次时会拿到更晚的日期，休息过滤整条空转）。
            全部按英国日历比较，避免凌晨场次把自己算成上一场。"""
            e = zh2en.get(team.strip())
            ds = team_dates.get((div, e)) if e else None
            if not ds:
                return None
            uk = kickoff_uk_date(date_s, time_s)
            prev = None
            for d in ds:                # ds 已按日期升序
                if d < uk:
                    prev = d
                else:
                    break
            if not prev:
                return None
            try:
                d0 = datetime.strptime(prev, '%Y-%m-%d')
                d1 = datetime.strptime(uk, '%Y-%m-%d')
            except ValueError:
                return None
            return (d1 - d0).days

        # 线1 需要买入方 ELO：先把当季比分推演到最新，再逐场取评分
        try:
            elo_engine.refresh()
            print("  ELO 评分已刷新")
        except Exception as e:                      # noqa: BLE001
            print(f"  ⚠ ELO 刷新失败（{e}），本轮所有场次按缺评分处理，不会进推荐")

        rows = []
        for mid, r in best.items():
            # 口径：平博单家初盘（与 football-data PAHH/PAHA 同源同分布）
            # 水位差一律从原始价格重算，不信任日志里存的历史符号
            # （日志只增不改，早期行的符号约定与现版相反）
            try:
                linef = float(r.get('pin_open_line', '') or 0)
                hf_ = float(r['pin_open_h'])
                af_ = float(r['pin_open_a'])
                spf = spread((linef, hf_, af_))
            except (ValueError, KeyError, TypeError):
                spf, linef = None, None
            r = {**r, 'pin_open_spread': '' if spf is None else spf}
            # 底池 v3 初盘：15 联赛 + 非平手盘 + 命中 12 个格子之一 → 推荐，方向买低水方
            # 日志里 pin_open_h/a 存的是香港水位，judge 要十进制赔率 -> 各加 1
            verdict = (pool_judge(r['Div'], linef, hf_ + 1.0, af_ + 1.0)
                       if linef is not None else {'status': 'no_line', 'code': None, 'side': None})
            rule_no = verdict.get('code') or ''
            if linef is None:
                spf = None
            inb = 1 if verdict['status'] == 'ok' else 0
            pick = ('HOME' if verdict.get('side') == 'home'
                    else 'AWAY' if verdict.get('side') == 'away' else '')
            # ELO 不再是「单一门槛」，但 R4 三块坏段是硬性排除（2027-01-02 v5：R4 池内才推 3/4/5 星）。
            elo_d = (elo_engine.buy_diff(r['Div'], r['HomeTeam'], r['AwayTeam'],
                                         verdict.get('side'))
                     if verdict['status'] == 'ok' else None)
            r4_hit = False
            if inb == 1:
                _abs = elo_engine.diff(r['Div'], r['HomeTeam'], r['AwayTeam'])
                if _abs is None or elo_d is None:
                    r4_hit = True      # 缺 ELO 数据：按命中处理，宁可不推
                else:
                    _side = verdict.get('side')
                    _buy_abs = _abs[0] if _side == 'home' else _abs[1]
                    r4_hit = r4_blocked(elo_d, _buy_abs, _abs[0] + _abs[1])
            ok_line = inb

            # 休息天数只记录、不参与判定（底池统计口径不含休息日）
            side_team = (r['HomeTeam'] if pick == 'HOME'
                         else r['AwayTeam'] if pick == 'AWAY' else '')
            rd = rest_days(r['Div'], side_team, r['Date'], r.get('Time', '')) if side_team else None
            rest_known = 1 if rd is not None else 0
            ok_rest = 1

            watch = 1 if r['Div'] in WATCH_ONLY else 0
            if watch:
                pick = ''     # 观察不推：方向不再对外输出
            # 低水方若为让球方（热门）只进观察不推，判定与 feed 同源
            giver_low = is_giver_low_water(linef, verdict.get('side')) if inb == 1 else False
            final = int(inb == 1 and ok_line == 1 and ok_rest == 1
                        and pick != '' and watch == 0 and not giver_low and not r4_hit)
            rows.append({**r,
                         'in_base': inb, 'pick_side': pick, 'pass_line_rule': ok_line,
                         'rest_pick': '' if rd is None else rd,
                         'pass_rest': ok_rest, 'rest_known': rest_known,
                         'watch_only': watch, 'final': final, 'rule_no': rule_no,
                         'elo_diff': '' if elo_d is None else elo_d})
        rows.sort(key=lambda x: (x['Date'], x['Time']))

        # 自检：买的那一边水位必须严格更低（抓方向反了的错误）
        # 直接比主客两边水位，不绕让方/受让方，避免二次映射出错
        bad = []
        for r in rows:
            if r['final'] != 1:
                continue
            h_ = float(r['pin_open_h']); a_ = float(r['pin_open_a'])
            mine, other = (h_, a_) if r['pick_side'] == 'HOME' else (a_, h_)
            if not mine < other:
                bad.append(r)
        if bad:
            raise RuntimeError(
                f"方向自检失败：{len(bad)} 场买到了高水位一方 → "
                + "; ".join(f"{r['HomeTeam']}vs{r['AwayTeam']}" for r in bad[:5]))

        with LOCK.open('w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=LOCK_FIELDS, extrasaction='ignore')
            w.writeheader()
            w.writerows(rows)
        inbase = [r for r in rows if r['in_base'] == 1 and r.get('pass_line_rule') == 1]
        finals = [r for r in rows if r['final'] == 1]
        print(f"✓ {LOCK.name}  {VERSION}")
        print(f"  共 {len(rows)} 场 | 过步1-4 {len(inbase)} 场 | 可用 {len(finals)} 场"
              f" | 休息天数已知 {sum(1 for r in rows if r['rest_known'] == 1)} 场"
              f" | 观察不推 {sum(1 for r in rows if r['watch_only'] == 1)} 场")
        for r in finals[:10]:
            print(f"    {r['Div']} {r['Date']} {r['Time']} {r['HomeTeam']}vs{r['AwayTeam']} "
                  f"让{float(r['pin_open_line']):+.2f} 差{float(r['pin_open_spread']):+.2f} → {r['pick_side']} "
                  f"休息{r['rest_pick'] or '?'}天")

    if errors:
        print(f"\n⚠ {len(errors)} 条失败：")
        for e in errors[:10]:
            print("   ", e)
        if not new_rows:
            # 自动发布时不能把“采集全失败”伪装成一次成功更新。
            return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
