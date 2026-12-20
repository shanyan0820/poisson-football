"""底池 v4 规则模块单元测试 + 全量数据回放自检

宽池：15 联赛、初盘水差 ≥0.20 买低水方，剔除 0.75 / 1.25 整档。
收盘：收盘水差 ≥0.20 即可买，不看盘口走向、不逐格。
"""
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
    def test_bucket_by_line_only(self):
        # 只看盘口绝对值分档，不区分让/受方向
        self.assertEqual(bp.cell_code(0.50, 0.70, 0.95), 'Q2')
        self.assertEqual(bp.cell_code(0.50, 0.95, 0.70), 'Q2')
        self.assertEqual(bp.cell_code(-0.50, 0.70, 0.95), 'Q2')
        self.assertEqual(bp.cell_code(-0.25, 0.95, 0.70), 'Q1')
        self.assertEqual(bp.cell_code(0.25, 0.70, 0.95), 'Q1')
        self.assertEqual(bp.cell_code(1.00, 0.95, 0.70), 'Q4')
        self.assertEqual(bp.cell_code(-1.00, 0.70, 0.95), 'Q4')
        self.assertEqual(bp.cell_code(0.0, 0.78, 1.06), 'F0')
        self.assertEqual(bp.cell_code(-1.50, 0.95, 0.70), 'Q6')
        self.assertEqual(bp.cell_code(1.75, 0.85, 1.10), 'Q7')
        self.assertEqual(bp.cell_code(-2.00, 0.95, 0.70), 'D8')
        self.assertEqual(bp.cell_code(3.25, 0.80, 1.05), 'D8')

    def test_spread_floor_020(self):
        self.assertIsNone(bp.cell_code(-0.50, 0.85, 0.70))   # 水差 0.15
        self.assertEqual(bp.cell_code(-0.50, 0.90, 0.70), 'Q2')  # 水差 0.20 含端点
        self.assertIsNone(bp.cell_code(0.0, 0.90, 1.00))     # 平手盘水差 0.10 不进
        self.assertIsNone(bp.cell_code(-0.50, 0.80, 0.80))   # 两边同水
        self.assertIsNone(bp.cell_code(-0.50, 0.0, 0.70))    # 水位非法

    def test_excluded_lines(self):
        # 0.75 / 1.25 整档剔除（不分主客、不分让受）
        self.assertIsNone(bp.cell_code(0.75, 0.70, 0.95))
        self.assertIsNone(bp.cell_code(0.75, 0.95, 0.70))
        self.assertIsNone(bp.cell_code(-0.75, 0.70, 0.95))
        self.assertIsNone(bp.cell_code(-1.25, 0.95, 0.70))
        self.assertIsNone(bp.cell_code(1.25, 0.80, 1.05))
        # 相邻档不受影响
        self.assertEqual(bp.cell_code(0.50, 0.70, 0.95), 'Q2')
        self.assertEqual(bp.cell_code(1.00, 0.70, 0.95), 'Q4')
        self.assertEqual(bp.cell_code(1.50, 0.70, 0.95), 'Q6')

    def test_deep_giver_now_allowed(self):
        # 宽池不再剔除深盘让球方低水，也不再要求 1.75 必须主让
        self.assertEqual(bp.cell_code(-1.50, 0.70, 0.95), 'Q6')
        self.assertEqual(bp.cell_code(1.75, 0.85, 1.10), 'Q7')
        self.assertEqual(bp.cell_code(2.00, 0.95, 0.70), 'D8')

    def test_judge_league_and_side(self):
        v = bp.judge('T1', -0.50, 1.70, 1.95)
        self.assertEqual(v['status'], 'league')
        v = bp.judge('E0', -0.50, 1.70, 1.95)    # 主水 0.70 低 -> 买主
        self.assertEqual(v['status'], 'ok')
        self.assertEqual(v['code'], 'Q2')
        self.assertEqual(v['side'], 'home')
        self.assertAlmostEqual(v['buy_water'], 0.70)
        v = bp.judge('E0', -0.75, 1.70, 1.95)
        self.assertEqual(v['status'], 'no_rule')   # 0.75 剔除


class CloseStateTests(unittest.TestCase):
    """收盘状态文案：盘口走向 + 水位变化/水位档（仅展示用）。"""

    def test_flat_states(self):
        self.assertEqual(bp.close_state('flat', 0.80, 0.83), '不动·升水')
        self.assertEqual(bp.close_state('flat', 0.80, 0.77), '不动·降水')
        self.assertEqual(bp.close_state('flat', 0.80, 0.81), '不动·持平')

    def test_up_down_states(self):
        self.assertEqual(bp.close_state('up', 0.80, 0.84), '升盘·低水')
        self.assertEqual(bp.close_state('up', 0.80, 0.92), '升盘·中水')
        self.assertEqual(bp.close_state('up', 0.80, 1.02), '升盘·高水')
        self.assertEqual(bp.close_state('down', 0.80, 0.85), '降盘·低水')
        self.assertEqual(bp.close_state('flip', 0.80, 0.70), '翻盘')


class CloseHintTests(unittest.TestCase):
    """收盘两档：只看收盘水差 ≥0.20。"""

    def test_gap_hit(self):
        h = bp.close_hint(0.80, 1.05, close_line=-0.50, open_line=-0.50,
                          cell='Q2', open_buy=0.80)
        self.assertEqual(h['tier'], 'buy')
        self.assertEqual(h['state'], '不动·持平')
        self.assertEqual(h['settle'], 'close')
        self.assertEqual(h['close_gap'], 0.25)

    def test_gap_miss(self):
        h = bp.close_hint(0.94, 0.98, close_line=-0.50, open_line=-0.50,
                          cell='Q2', open_buy=0.80)
        self.assertEqual(h['tier'], 'watch')
        self.assertEqual(h['close_gap'], 0.04)

    def test_gap_exactly_020(self):
        h = bp.close_hint(0.80, 1.00, close_line=-0.50, open_line=-0.50, cell='Q2')
        self.assertEqual(h['tier'], 'buy')
        h2 = bp.close_hint(0.85, 1.00, close_line=-0.50, open_line=-0.50, cell='Q2')
        self.assertEqual(h2['tier'], 'watch')

    def test_reversed_water_is_watch(self):
        # 推荐方到收盘变成高水方：水差为负，绝不可买
        h = bp.close_hint(1.02, 0.78, close_line=-0.25, open_line=-0.50, cell='Q1')
        self.assertEqual(h['tier'], 'watch')
        self.assertEqual(h['state'], '降盘·高水')

    def test_move_does_not_matter(self):
        # 同样的水差，升盘/降盘/翻盘判定结果一致
        for cl, ol in ((-0.50, -0.50), (-0.75, -0.50), (-0.25, -0.50), (0.50, -0.50)):
            h = bp.close_hint(0.80, 1.05, close_line=cl, open_line=ol, cell='Q2')
            self.assertEqual(h['tier'], 'buy', (cl, ol))

    def test_f0_now_allowed(self):
        # 平手盘收盘档已开放，只看水差
        h = bp.close_hint(0.80, 1.05, close_line=0.0, open_line=0.0, cell='F0')
        self.assertEqual(h['tier'], 'buy')

    def test_unknown_cell_still_judged_by_gap(self):
        # 老台账没有格子编码时，按水差照样能判（不再因缺格子而一律观察）
        h = bp.close_hint(0.80, 1.05, close_line=-0.50, open_line=-0.50, cell=None)
        self.assertEqual(h['tier'], 'buy')

    def test_missing_water(self):
        self.assertEqual(bp.close_hint(None, 1.00, close_line=-0.5, open_line=-0.5,
                                       cell='Q1', open_buy=0.8)['tier'], 'watch')
        self.assertEqual(bp.close_hint(0.80, None, close_line=-0.5, open_line=-0.5,
                                       cell='Q1')['tier'], 'watch')

    def test_label_uses_team_name(self):
        h = bp.close_hint(0.80, 1.10, buy_team='曼联', close_line=-0.50,
                          open_line=-0.50, cell='Q2', open_buy=0.80)
        self.assertEqual(h['label'], '收盘可买 曼联')
        h2 = bp.close_hint(1.02, 0.78, buy_team='曼联', close_line=-0.25,
                           open_line=-0.50, cell='Q1', open_buy=0.80)
        self.assertEqual(h2['label'], '观察 曼联（不下注）')

    def test_close_tier_meta(self):
        self.assertEqual(bp.CLOSE_TIERS['buy']['n'], 2728)
        self.assertEqual(bp.CLOSE_TIERS['watch']['n'], 7846)
        self.assertAlmostEqual(bp.CLOSE_TIERS['buy']['wr'], 56.07)
        self.assertAlmostEqual(bp.CLOSE_TIERS['watch']['wr'], 49.41)
        self.assertEqual(bp.CLOSE_TIERS['buy']['pos'], '7/7')
        self.assertAlmostEqual(bp.CLOSE_MIN_GAP, 0.20)

    def test_whitelist_removed(self):
        self.assertFalse(hasattr(bp, 'CLOSE_ALLOW'))


@unittest.skipUnless(os.path.isdir(CACHE) and os.path.exists(os.path.join(CACHE, 'mmz4281_1920_E0.csv')),
                     '本地无七季缓存，跳过全量回放（云主机上跑）')
class FullReplayTests(unittest.TestCase):
    """全量七季回放：宽池 10,576 注 54.52%（初盘口径）。"""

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
        self.assertEqual(n, 10576)
        wr = winrate((counts['fw'], counts['hw'], counts['hl'], counts['fl']))
        self.assertAlmostEqual(wr, 54.52, places=2)
        expected = {'F0': 2269, 'Q1': 4673, 'Q2': 1796, 'Q4': 1063,
                    'Q6': 364, 'Q7': 138, 'D8': 273}
        for code, cnt in expected.items():
            self.assertEqual(counts[code], cnt, code)


@unittest.skipUnless(os.path.isdir(CACHE) and os.path.exists(os.path.join(CACHE, 'mmz4281_1920_E0.csv')),
                     '本地无七季缓存，跳过收盘回放（云主机上跑）')
class CloseReplayTests(unittest.TestCase):
    """收盘档七季回放：可买 2,728 注 56.07%、7/7 季、最低 53.3；观察 7,846 注 49.41%。"""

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
        self.assertEqual(n_buy, 2728)
        self.assertEqual(n_watch, 7846)
        bc = collections.Counter()
        for c in buy.values():
            bc.update(c)
        wr = winrate((bc['fw'], bc['hw'], bc['hl'], bc['fl']))
        self.assertAlmostEqual(wr, 56.07, places=2)
        per = []
        for s in SEASONS:
            c = buy[s]
            if sum(c.values()) == 0:
                continue
            per.append(round(winrate((c['fw'], c['hw'], c['hl'], c['fl'])), 1))
        self.assertEqual(len(per), 7)
        self.assertTrue(all(v > 50 for v in per), per)
        self.assertAlmostEqual(min(per), 53.3, places=1)
        wc = collections.Counter()
        for c in watch.values():
            wc.update(c)
        self.assertAlmostEqual(winrate((wc['fw'], wc['hw'], wc['hl'], wc['fl'])), 49.41, places=2)


if __name__ == '__main__':
    unittest.main()
