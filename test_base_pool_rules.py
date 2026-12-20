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
        # 平手盘：水差 ≥0.20 入 F0，不足 0.20 不进
        self.assertEqual(bp.cell_code(0.0, 0.78, 1.06), 'F0')
        self.assertIsNone(bp.cell_code(0.0, 0.90, 1.00))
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


class CloseStateTests(unittest.TestCase):
    """收盘状态：盘口走向 + 水位变化/水位档，10 种。"""

    def test_flat_states(self):
        self.assertEqual(bp.close_state('flat', 0.80, 0.83), '不动·升水')
        self.assertEqual(bp.close_state('flat', 0.80, 0.77), '不动·降水')
        self.assertEqual(bp.close_state('flat', 0.80, 0.81), '不动·持平')

    def test_up_down_states(self):
        self.assertEqual(bp.close_state('up', 0.80, 0.84), '升盘·低水')
        self.assertEqual(bp.close_state('up', 0.80, 0.92), '升盘·中水')
        self.assertEqual(bp.close_state('up', 0.80, 1.02), '升盘·高水')
        self.assertEqual(bp.close_state('down', 0.80, 0.85), '降盘·低水')
        self.assertEqual(bp.close_state('down', 0.80, 0.99), '降盘·中水')
        self.assertEqual(bp.close_state('down', 0.80, 1.00), '降盘·高水')
        self.assertEqual(bp.close_state('flip', 0.80, 0.70), '翻盘')


class CloseHintTests(unittest.TestCase):
    """收盘两档：格 × 收盘状态命中白名单 -> 可买；其余 -> 观察不下注。"""

    def test_whitelist_hit(self):
        h = bp.close_hint(0.80, 1.05, close_line=-0.50, open_line=-0.50,
                          cell='S2R', open_buy=0.80)
        self.assertEqual(h['tier'], 'buy')
        self.assertEqual(h['state'], '不动·持平')
        self.assertEqual(h['settle'], 'close')
        self.assertEqual(h['close_gap'], 0.25)

    def test_whitelist_miss_by_state(self):
        # S1R 降盘不在白名单（只留 不动/升盘/翻盘）
        h = bp.close_hint(1.02, 0.78, close_line=-0.25, open_line=-0.50,
                          cell='S1R', open_buy=0.80)
        self.assertEqual(h['state'], '降盘·高水')
        self.assertEqual(h['tier'], 'watch')

    def test_same_state_differs_by_cell(self):
        # 同为降盘：S2R 可买、S2G 不可买
        args = dict(close_line=-0.25, open_line=-0.50, open_buy=0.84)
        self.assertEqual(bp.close_hint(0.79, 1.03, cell='S2R', **args)['tier'], 'buy')
        self.assertEqual(bp.close_hint(0.79, 1.03, cell='S2G', **args)['tier'], 'watch')

    def test_unknown_cell_is_watch(self):
        self.assertEqual(bp.close_hint(0.80, 1.05, close_line=-0.50,
                                       open_line=-0.50, cell=None, open_buy=0.80)['tier'],
                         'watch')

    def test_missing_water(self):
        self.assertEqual(bp.close_hint(None, 1.00, close_line=-0.5, open_line=-0.5,
                                       cell='S1R', open_buy=0.8)['tier'], 'watch')

    def test_label_uses_team_name(self):
        h = bp.close_hint(0.80, 1.10, buy_team='曼联', close_line=-0.50,
                          open_line=-0.50, cell='S2R', open_buy=0.80)
        self.assertEqual(h['label'], '收盘可买 曼联')
        h2 = bp.close_hint(1.02, 0.78, buy_team='曼联', close_line=-0.25,
                           open_line=-0.50, cell='S1R', open_buy=0.80)
        self.assertEqual(h2['label'], '观察 曼联（不下注）')

    def test_allow_table_covers_all_cells(self):
        # 11 个让球格 + F0 平手盘（收盘档不开，故意留空）
        self.assertEqual(len(bp.CLOSE_ALLOW), 12)
        self.assertTrue(bp.CLOSE_ALLOW['S4G'])
        self.assertEqual(bp.CLOSE_ALLOW['F0'], ())
        for code, v in bp.CLOSE_ALLOW.items():
            if code == 'F0':
                continue
            self.assertTrue(v, code)
            for mv in v:
                self.assertIn(mv, bp.CLOSE_ALLOW_MOVES, code)
                self.assertEqual(bp.close_tier_state(code, mv)[0], 'buy', f'{code}/{mv}')

    def test_s4g_states(self):
        for mv in bp.CLOSE_ALLOW['S4G']:
            self.assertEqual(bp.close_tier_state('S4G', mv)[0], 'buy', mv)
        self.assertEqual(bp.close_tier_state('S4G', 'up')[0], 'watch')

    def test_no_water_gate(self):
        # 旧水位门槛（≤0.85 且 ≥0.20）已下线：只要白名单命中，水位虚高/水差极小也判可买
        h = bp.close_hint(0.94, 0.98, close_line=-0.50, open_line=-0.50,
                          cell='S2G', open_buy=0.80)
        self.assertEqual(h['state'], '不动·升水')
        self.assertEqual(h['tier'], 'buy')
        self.assertEqual(h['close_gap'], 0.04)
        h2 = bp.close_hint(0.86, 1.30, close_line=-0.50, open_line=-0.50,
                           cell='S2G', open_buy=0.84)
        self.assertEqual(h2['state'], '不动·持平')
        self.assertEqual(h2['tier'], 'buy')

    def test_old_gate_helpers_removed(self):
        self.assertFalse(hasattr(bp, 'close_water_gate'))
        self.assertFalse(hasattr(bp, 'CLOSE_MAX_WATER'))
        self.assertFalse(hasattr(bp, 'CLOSE_MIN_GAP'))

    def test_close_tier_meta(self):
        self.assertEqual(bp.CLOSE_TIERS['buy']['n'], 6938)
        self.assertEqual(bp.CLOSE_TIERS['watch']['n'], 2288)
        self.assertAlmostEqual(bp.CLOSE_TIERS['buy']['wr'], 52.82)
        self.assertAlmostEqual(bp.CLOSE_TIERS['watch']['wr'], 46.71)
        self.assertEqual(bp.CLOSE_TIERS['buy']['pos'], '7/7')


@unittest.skipUnless(os.path.isdir(CACHE) and os.path.exists(os.path.join(CACHE, 'mmz4281_1920_E0.csv')),
                     '本地无七季缓存，跳过全量回放（云主机上跑）')
class FullReplayTests(unittest.TestCase):
    """全量七季回放：格子判定 + 赢盘率必须与冻结成绩一致（11,496 / 54.64%，含 F0 平手盘）"""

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
        self.assertEqual(n, 11496)
        wr = winrate((counts['fw'], counts['hw'], counts['hl'], counts['fl']))
        self.assertAlmostEqual(wr, 54.64, places=2)
        expected = {'S1R': 3066, 'S1G': 1607, 'S2R': 1194, 'S2G': 602,
                    'S3R': 639, 'S4R': 645, 'S4G': 418,
                    'D5R': 500, 'D6R': 88, 'D7R': 121, 'D8R': 347,
                    'F0': 2269}
        for code, cnt in expected.items():
            self.assertEqual(counts[code], cnt, code)


@unittest.skipUnless(os.path.isdir(CACHE) and os.path.exists(os.path.join(CACHE, 'mmz4281_1920_E0.csv')),
                     '本地无七季缓存，跳过收盘回放（云主机上跑）')
class CloseReplayTests(unittest.TestCase):
    """收盘档七季回放：只看白名单，可买 5,844 注 53.48%、7/7、最低 50.4"""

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
                        if code is None or code == 'F0':
                            continue      # F0 平手盘收盘档不开，不进收盘档统计
                        low_home = ph - 1 < pa - 1
                        cb = cp - 1 if low_home else ca - 1
                        co = ca - 1 if low_home else cp - 1
                        if cb <= 0 or co <= 0:
                            continue
                        h = bp.close_hint(cb, co, close_line=cl, open_line=line,
                                          cell=code, open_buy=ph - 1 if low_home else pa - 1)
                        tier = h['tier']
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
        self.assertEqual(n_buy, 6938)
        self.assertEqual(n_watch, 2288)
        bc = collections.Counter()
        for c in buy.values():
            bc.update(c)
        wr = winrate((bc['fw'], bc['hw'], bc['hl'], bc['fl']))
        self.assertAlmostEqual(wr, 52.82, places=2)
        per = []
        for s in SEASONS:
            c = buy[s]
            if sum(c.values()) == 0:
                continue
            per.append(round(winrate((c['fw'], c['hw'], c['hl'], c['fl'])), 1))
        self.assertEqual(len(per), 7)
        self.assertTrue(all(v > 50 for v in per), per)
        self.assertAlmostEqual(min(per), 51.5, places=1)
        wc = collections.Counter()
        for c in watch.values():
            wc.update(c)
        self.assertAlmostEqual(winrate((wc['fw'], wc['hw'], wc['hl'], wc['fl'])), 46.71, places=2)


if __name__ == '__main__':
    unittest.main()
