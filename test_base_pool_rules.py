"""底池 v3 规则模块单元测试 + 全量数据回放自检"""
import csv
import os
import unittest

import base_pool_rules as bp

CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     'data', 'research', 'cache-old-seasons')
SEASONS = ['1516', '1617', '1718', '1819', '1920', '2021', '2122', '2223', '2324', '2425', '2526']
DIVS = ['E0', 'E1', 'D1', 'D2', 'F1', 'F2', 'I1', 'I2', 'N1', 'P1', 'SC0', 'SP1', 'SP2', 'T1', 'G1', 'B1']


def settle(m):
    if m > 0.25:
        return 1.0
    if m > 0.0:
        return 0.5
    if m == 0.0:
        return 0.0
    if m >= -0.25:
        return -0.5
    return -1.0


def winrate(counts):
    fw, hw, hl, fl = counts
    num = fw + hw / 2
    den = num + fl + hl / 2
    return 100 * num / den if den else 0


class CellCodeTests(unittest.TestCase):
    def test_shallow_recv_and_giver(self):
        # 客队让 0.50、客队低水 → 让方低水；主队低水 → 受方低水
        self.assertEqual(bp.cell_code(0.50, 0.70, 0.95), 'S2R')
        self.assertEqual(bp.cell_code(0.50, 0.95, 0.70), 'S2G')
        # 主队让盘：主队低水=让方低水，主队高水=受方低水
        self.assertEqual(bp.cell_code(-0.50, 0.70, 0.95), 'S2G')
        self.assertEqual(bp.cell_code(-0.50, 0.95, 0.70), 'S2R')
        self.assertEqual(bp.cell_code(-0.25, 0.95, 0.70), 'S1R')
        self.assertEqual(bp.cell_code(0.75, 0.70, 0.95), 'S3R')   # 客让0.75、主队受让且低水
        self.assertIsNone(bp.cell_code(0.75, 0.95, 0.70))   # 0.75 让方低水已剔除
        self.assertEqual(bp.cell_code(1.00, 0.95, 0.70), 'S4G')   # 客让1.00、客队让方低水
        self.assertEqual(bp.cell_code(1.00, 0.70, 0.95), 'S4R')

    def test_shallow_needs_020_spread(self):
        self.assertIsNone(bp.cell_code(-0.50, 0.85, 0.70))   # 水差 0.15
        self.assertEqual(bp.cell_code(-0.50, 0.90, 0.70), 'S2R')  # 水差 0.20 含端点

    def test_deep_cells(self):
        self.assertIsNone(bp.cell_code(-1.25, 0.90, 0.70))         # 差 0.20 正好在空心段边界
        self.assertEqual(bp.cell_code(-1.25, 0.95, 0.70), 'D5R')   # 差 0.25
        self.assertEqual(bp.cell_code(-1.25, 0.80, 0.70), 'D5R')
        self.assertEqual(bp.cell_code(-1.50, 0.95, 0.70), 'D6R')   # 主让 1.50 差 0.25
        self.assertIsNone(bp.cell_code(-1.50, 0.80, 0.70))         # 主让 1.50 薄水差不做（差 0.10）
        self.assertIsNone(bp.cell_code(1.50, 0.95, 0.70))          # 客让 1.50 不做
        self.assertEqual(bp.cell_code(-1.75, 0.85, 0.70), 'D7R')
        self.assertIsNone(bp.cell_code(1.75, 0.85, 0.70))          # 客让 1.75 不做
        self.assertEqual(bp.cell_code(-2.00, 0.95, 0.70), 'D8R')

    def test_deep_giver_rejected(self):
        # 深盘让球方低水一律不进
        self.assertIsNone(bp.cell_code(-1.25, 0.70, 0.95))
        self.assertIsNone(bp.cell_code(2.00, 0.95, 0.70))   # 客让 2.00，客队低水=让方低水

    def test_deep_gap_020_025_rejected(self):
        self.assertIsNone(bp.cell_code(-1.25, 0.90, 0.70))  # 差 0.20 落空心段
        self.assertIsNone(bp.cell_code(-1.25, 0.72, 0.95))  # 差 0.23 空心段

    def test_basic_rejections(self):
        self.assertIsNone(bp.cell_code(0.0, 0.90, 0.70))
        self.assertIsNone(bp.cell_code(-0.50, 0.80, 0.80))
        self.assertIsNone(bp.cell_code(-0.50, 0.0, 0.70))

    def test_judge_league_and_side(self):
        v = bp.judge('T1', -0.50, 1.70, 1.95)
        self.assertEqual(v['status'], 'league')
        v = bp.judge('E0', -0.50, 1.70, 1.95)    # 主水 0.70 低
        self.assertEqual(v['status'], 'ok')
        self.assertEqual(v['code'], 'S2G')
        self.assertEqual(v['side'], 'home')
        self.assertAlmostEqual(v['buy_water'], 0.70)


class CloseHintTests(unittest.TestCase):
    """收盘两档：推荐方收盘水位 ≤0.85 且收盘水差 ≥0.20 -> 可买；其余 -> 观察不下注。"""

    def test_buy(self):
        self.assertEqual(bp.close_hint(0.80, 1.05)['tier'], 'buy')
        self.assertEqual(bp.close_hint(0.85, 1.05)['tier'], 'buy')   # 水位边界
        self.assertEqual(bp.close_hint(0.70, 1.02)['tier'], 'buy')
        self.assertEqual(bp.close_hint(0.80, 1.00)['tier'], 'buy')   # 水差刚好 0.20

    def test_watch_water_above(self):
        self.assertEqual(bp.close_hint(0.86, 1.10)['tier'], 'watch')
        self.assertEqual(bp.close_hint(0.90, 1.30)['tier'], 'watch')
        self.assertEqual(bp.close_hint(1.00, 1.30)['tier'], 'watch')

    def test_watch_gap_short(self):
        self.assertEqual(bp.close_hint(0.80, 0.95)['tier'], 'watch')   # 水差 0.15
        self.assertEqual(bp.close_hint(0.85, 1.04)['tier'], 'watch')   # 水差 0.19

    def test_missing_or_inverted(self):
        self.assertEqual(bp.close_hint(None, 1.00)['tier'], 'watch')
        self.assertEqual(bp.close_hint(0.80, None)['tier'], 'watch')
        self.assertEqual(bp.close_hint(1.05, 0.85)['tier'], 'watch')   # 倒挂

    def test_line_move_does_not_decide(self):
        # 同样收盘水位，盘口升/降/不动都判同一档
        for ol, cl in ((-0.50, -0.25), (-0.50, -0.75), (-0.50, -0.50)):
            h = bp.close_hint(0.80, 1.05, close_line=cl, open_line=ol)
            self.assertEqual(h['tier'], 'buy')
            self.assertEqual(h['settle'], 'close')
            self.assertEqual(h['close_gap'], 0.25)

    def test_label_uses_team_name(self):
        h = bp.close_hint(0.80, 1.10, buy_team='曼联', close_line=-0.50, open_line=-0.50)
        self.assertEqual(h['label'], '收盘可买 曼联')
        self.assertEqual(bp.close_hint(0.95, 1.10, buy_team='曼联')['label'], '观察 曼联（不下注）')
        self.assertEqual(bp.close_hint(0.80, 1.10)['label'], '收盘可买')

    def test_close_tier_meta(self):
        self.assertEqual(bp.CLOSE_TIERS['buy']['n'], 2197)
        self.assertEqual(bp.CLOSE_TIERS['watch']['n'], 7029)
        self.assertAlmostEqual(bp.CLOSE_TIERS['buy']['wr'], 56.19)
        self.assertAlmostEqual(bp.CLOSE_TIERS['watch']['wr'], 49.89)
        self.assertEqual(bp.CLOSE_MAX_WATER, 0.85)
        self.assertEqual(bp.CLOSE_MIN_GAP, 0.20)


@unittest.skipUnless(os.path.isdir(CACHE) and os.path.exists(os.path.join(CACHE, 'mmz4281_1920_E0.csv')),
                     '本地无七季缓存，跳过全量回放（云主机上跑）')
class FullReplayTests(unittest.TestCase):
    """全量七季回放：格子判定 + 赢盘率必须与冻结成绩一致（9,227 / 54.48%）"""

    def test_replay(self):
        import collections
        counts = collections.Counter()
        n = 0
        for s in SEASONS:
            for d in DIVS:
                if d == 'T1':
                    continue
                fp = os.path.join(CACHE, f'mmz4281_{s}_{d}.csv')
                if not os.path.exists(fp):
                    continue
                with open(fp, encoding='utf-8-sig') as f:
                    for r in csv.DictReader(f):
                        try:
                            hg, ag = int(r['FTHG']), int(r['FTAG'])
                            line, ph, pa = float(r['AHh']), float(r['PAHH']), float(r['PAHA'])
                        except (TypeError, ValueError, KeyError):
                            continue
                        code = bp.cell_code(line, ph - 1, pa - 1)
                        if code is None:
                            continue
                        u = settle(hg - ag + line)
                        if not (ph - 1 < pa - 1):
                            u = -u
                        n += 1
                        counts[{1.0: 'fw', 0.5: 'hw', 0.0: 'push', -0.5: 'hl', -1.0: 'fl'}[u]] += 1
                        counts[code] += 1
        self.assertEqual(n, 9227)
        wr = winrate((counts['fw'], counts['hw'], counts['hl'], counts['fl']))
        self.assertAlmostEqual(wr, 54.48, places=2)
        expected = {'S1R': 3066, 'S1G': 1607, 'S2R': 1194, 'S2G': 602,
                    'S3R': 639, 'S4R': 645, 'S4G': 418,
                    'D5R': 500, 'D6R': 88, 'D7R': 121, 'D8R': 347}
        for code, cnt in expected.items():
            self.assertEqual(counts[code], cnt, code)


@unittest.skipUnless(os.path.isdir(CACHE) and os.path.exists(os.path.join(CACHE, 'mmz4281_1920_E0.csv')),
                     '本地无七季缓存，跳过收盘回放（云主机上跑）')
class CloseReplayTests(unittest.TestCase):
    """收盘档七季回放：按收盘盘口 + 收盘水位结算，可买 2,197 注 56.19%、7/7、最低 53.0"""

    def test_close_replay(self):
        import collections
        buy = {s: collections.Counter() for s in SEASONS}
        watch = {s: collections.Counter() for s in SEASONS}
        n_buy = n_watch = 0
        for s in SEASONS:
            for d in DIVS:
                if d == 'T1':
                    continue
                fp = os.path.join(CACHE, f'mmz4281_{s}_{d}.csv')
                if not os.path.exists(fp):
                    continue
                with open(fp, encoding='utf-8-sig') as f:
                    for r in csv.DictReader(f):
                        try:
                            hg, ag = int(r['FTHG']), int(r['FTAG'])
                            line, ph, pa = float(r['AHh']), float(r['PAHH']), float(r['PAHA'])
                            cl, cp, ca = float(r['AHCh']), float(r['PCAHH']), float(r['PCAHA'])
                        except (TypeError, ValueError, KeyError):
                            continue
                        code = bp.cell_code(line, ph - 1, pa - 1)
                        if code is None:
                            continue
                        low_home = ph - 1 < pa - 1
                        cb = cp - 1 if low_home else ca - 1
                        co = ca - 1 if low_home else cp - 1
                        if cb <= 0 or co <= 0:
                            continue
                        tier, _ = bp.close_tier(cb, co)
                        u = settle(hg - ag + cl)
                        if not low_home:
                            u = -u
                        key = {1.0: 'fw', 0.5: 'hw', 0.0: 'push', -0.5: 'hl', -1.0: 'fl'}[u]
                        if tier == 'buy':
                            n_buy += 1
                            buy[s][key] += 1
                        else:
                            n_watch += 1
                            watch[s][key] += 1
        self.assertEqual(n_buy, 2197)
        self.assertEqual(n_watch, 7029)
        bc = collections.Counter()
        for c in buy.values():
            bc.update(c)
        wr = winrate((bc['fw'], bc['hw'], bc['hl'], bc['fl']))
        self.assertAlmostEqual(wr, 56.19, places=2)
        per = []
        for s in SEASONS:
            c = buy[s]
            if sum(c.values()) == 0:
                continue
            per.append(round(winrate((c['fw'], c['hw'], c['hl'], c['fl'])), 1))
        self.assertEqual(len(per), 7)
        self.assertTrue(all(v > 50 for v in per), per)
        self.assertAlmostEqual(min(per), 53.0, places=1)
        wc = collections.Counter()
        for c in watch.values():
            wc.update(c)
        self.assertAlmostEqual(winrate((wc['fw'], wc['hw'], wc['hl'], wc['fl'])), 49.89, places=2)


if __name__ == '__main__':
    unittest.main()
