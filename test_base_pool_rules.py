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
    def test_tiers(self):
        # 盘口不动 + 我方不升水 -> 信号强
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.80)['tier'], 'strong')
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.84)['tier'], 'strong')  # 升 0.01 仍算不升水
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.78)['tier'], 'strong')  # 降水
        # 盘口不动 + 明显升水 -> 信号弱
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.88)['tier'], 'weak')
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.90)['tier'], 'weak')
        # 降盘 + 升水 -> 信号弱（仅受方低水成立）
        self.assertEqual(bp.close_hint(-0.50, -0.25, 0.85, 0.88, role='recv')['tier'], 'weak')
        self.assertEqual(bp.close_hint(-0.50, -0.25, 0.85, 0.88, role='giver')['tier'], 'weak')  # 升水≤0.10 不分角色
        # 升盘 + 升水 -> 反买档已下线，一律放弃
        self.assertEqual(bp.close_hint(-0.50, -0.75, 0.85, 0.88, role='giver')['tier'], 'drop')
        self.assertEqual(bp.close_hint(-0.50, -0.75, 0.85, 0.88, role='recv')['tier'], 'drop')
        # 盘口动了但水位没升 / 翻盘 -> 放弃
        self.assertEqual(bp.close_hint(-0.50, 0.25, 0.85, 0.82)['tier'], 'drop', '翻盘必须放弃')
        self.assertEqual(bp.close_hint(-0.50, -0.25, 0.85, 0.80)['tier'], 'drop')  # 降盘且水位没升
        self.assertEqual(bp.close_hint(-0.50, 0.25, 0.85, 0.90)['tier'], 'drop')
        self.assertEqual(bp.close_hint(-0.50, 0.0, 0.85, 0.90, role='recv')['tier'], 'weak')  # 降到平手=降盘

    def test_label(self):
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.80, '曼联', '切尔西')['label'], '信号强 维持 曼联')
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.90, '曼联', '切尔西')['label'], '信号弱 维持 曼联')
        self.assertEqual(bp.close_hint(-0.50, -0.75, 0.85, 0.90, '曼联', '切尔西', role='giver')['label'], '放弃')
        self.assertEqual(bp.close_hint(-0.50, -0.25, 0.85, 0.78, '曼联', '切尔西')['label'], '放弃')

    def test_rise_over_010_always_drop(self):
        for cl in (-0.75, -0.50, -0.25, 0.0):
            for role in ('recv', 'giver'):
                self.assertEqual(bp.close_hint(-0.50, cl, 0.85, 0.98, role=role)['tier'], 'drop')
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.96)['tier'], 'drop')   # 升 0.11
        self.assertEqual(bp.close_hint(-0.50, -0.50, 0.85, 0.95)['tier'], 'weak')    # 升 0.10 含端点

    def test_no_reverse_any_more(self):
        for cl in (-0.25, -0.50, 0.0, 0.25):
            for cb in (0.70, 0.80, 0.85, 0.90):
                self.assertNotEqual(bp.close_hint(-0.50, cl, 0.85, cb, role='giver')['tier'], 'reverse')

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


if __name__ == '__main__':
    unittest.main()
