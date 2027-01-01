"""宽池初盘 v4 + 稳健双向收盘规则测试与七季全量回放。

初盘：15 联赛、初盘水差 ≥0.20 买低水方，剔除 0.75 / 1.25 整档，保持 v4 不变。
收盘：同向水差 ≥0.20 买原方向；反向水差 ≤−0.25 改买对方；其余观察。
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
        # 2027-01-01 起盘口一刀不剔：深盘同样有编码
        self.assertEqual(bp.cell_code(-2.00, 0.95, 0.70), 'Q8')
        self.assertEqual(bp.cell_code(3.25, 0.80, 1.05), 'Q13')

    def test_spread_floor_020(self):
        self.assertIsNone(bp.cell_code(-0.50, 0.85, 0.70))   # 水差 0.15
        self.assertEqual(bp.cell_code(-0.50, 0.90, 0.70), 'Q2')  # 水差 0.20 含端点
        self.assertIsNone(bp.cell_code(0.0, 0.90, 1.00))     # 平手盘水差 0.10 不进
        self.assertIsNone(bp.cell_code(-0.50, 0.80, 0.80))   # 两边同水
        self.assertIsNone(bp.cell_code(-0.50, 0.0, 0.70))    # 水位非法

    def test_excluded_lines(self):
        # 0.75 / 1.25 整档不再剔除（2027-01-01 起盘口一刀不剔）
        self.assertEqual(bp.cell_code(0.75, 0.70, 0.95), 'Q3')
        self.assertEqual(bp.cell_code(0.75, 0.95, 0.70), 'Q3')
        self.assertEqual(bp.cell_code(-0.75, 0.70, 0.95), 'Q3')
        self.assertEqual(bp.cell_code(-1.25, 0.95, 0.70), 'Q5')
        self.assertEqual(bp.cell_code(1.25, 0.80, 1.05), 'Q5')
        # 相邻档不受影响
        self.assertEqual(bp.cell_code(0.50, 0.70, 0.95), 'Q2')
        self.assertEqual(bp.cell_code(1.00, 0.70, 0.95), 'Q4')
        self.assertEqual(bp.cell_code(1.50, 0.70, 0.95), 'Q6')

    def test_deep_lines_excluded(self):
        # 2.00 及以上深盘不再剔除
        for ln in (-2.00, 2.00, -2.25, 2.25, -2.50, 2.50, -3.00, 3.75):
            self.assertIsNotNone(bp.cell_code(ln, 0.70, 0.95), ln)
            self.assertIsNotNone(bp.cell_code(ln, 0.95, 0.70), ln)
        self.assertFalse(bp.line_excluded(2.00))
        self.assertFalse(bp.line_excluded(-2.25))
        self.assertFalse(bp.line_excluded(1.75))
        self.assertFalse(bp.line_excluded(0.50))
        self.assertEqual(bp.cell_code(-1.50, 0.70, 0.95), 'Q6')
        self.assertEqual(bp.cell_code(1.75, 0.85, 1.10), 'Q7')

    def test_deep_giver_now_allowed(self):
        # 宽池不剔除 1.75 及以内的深盘让球方低水，也不再要求 1.75 必须主让
        self.assertEqual(bp.cell_code(-1.50, 0.70, 0.95), 'Q6')
        self.assertEqual(bp.cell_code(1.75, 0.85, 1.10), 'Q7')
        self.assertEqual(bp.judge('E0', -2.00, 1.70, 1.95)['status'], 'ok')

    def test_judge_league_and_side(self):
        v = bp.judge('T1', -0.50, 1.70, 1.95)
        self.assertEqual(v['status'], 'league')
        v = bp.judge('E0', -0.50, 1.70, 1.95)    # 主水 0.70 低 -> 买主
        self.assertEqual(v['status'], 'ok')
        self.assertEqual(v['code'], 'Q2')
        self.assertEqual(v['side'], 'home')
        self.assertAlmostEqual(v['buy_water'], 0.70)
        v = bp.judge('E0', -0.75, 1.70, 1.95)
        self.assertEqual(v['status'], 'ok')        # 0.75 不再剔除
        self.assertEqual(v['code'], 'Q3')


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
    """收盘两档：水差 g 定同向/反向，再按推荐方视角盘口变化 dH 过滤。"""

    def test_gap_hit(self):
        h = bp.close_hint(0.80, 1.05, close_line=-0.50, open_line=-0.50,
                          cell='Q2', open_buy=0.80, rec_side='home')
        self.assertEqual(h['tier'], 'buy')
        self.assertEqual(h['line_dH'], 0.0)
        self.assertEqual(h['state'], '不动·持平')
        self.assertEqual(h['settle'], 'close')
        self.assertEqual(h['close_gap'], 0.25)

    def test_gap_miss(self):
        h = bp.close_hint(0.94, 0.98, close_line=-0.50, open_line=-0.50,
                          cell='Q2', open_buy=0.80, rec_side='home')
        self.assertEqual(h['tier'], 'watch')
        self.assertEqual(h['close_gap'], 0.04)

    def test_gap_exactly_020(self):
        h = bp.close_hint(0.80, 1.00, close_line=-0.50, open_line=-0.50, cell='Q2', rec_side='home')
        self.assertEqual(h['tier'], 'buy')
        h2 = bp.close_hint(0.85, 1.00, close_line=-0.50, open_line=-0.50, cell='Q2', rec_side='home')
        self.assertEqual(h2['tier'], 'watch')

    def test_reversed_water_is_watch(self):
        # 推荐方变成高水但反向幅度只有 0.24，仍不够稳健门槛
        h = bp.close_hint(1.02, 0.78, close_line=-0.25, open_line=-0.50, cell='Q1')
        self.assertEqual(h['tier'], 'watch')
        self.assertIsNone(h['direction'])
        self.assertEqual(h['state'], '降盘·高水')

    def test_reverse_gap_buys_other_side(self):
        # 推荐主队且盘口被推深（−0.50→−0.75，dH=−0.25）：反向买入成立并保留
        h = bp.close_hint(1.03, 0.78, buy_team='曼联', other_team='曼城',
                          close_line=-0.75, open_line=-0.50, cell='Q1', rec_side='home')
        self.assertEqual(h['tier'], 'buy')
        self.assertEqual(h['direction'], 'reverse')
        self.assertEqual(h['label'], '收盘可买 曼城')
        self.assertEqual(h['signed_gap'], -0.25)
        self.assertEqual(h['line_dH'], -0.25)

    def test_reverse_gap_inside_threshold_is_watch(self):
        h = bp.close_hint(1.02, 0.78, buy_team='曼联', other_team='曼城',
                          close_line=-0.25, open_line=-0.50, cell='Q1')
        self.assertEqual(h['tier'], 'watch')
        self.assertEqual(h['label'], '观察 曼联（不下注）')

    def test_line_filter_same_direction(self):
        # 同向买入（推荐主队，初盘 −0.50）：盘口不动/变浅保留，被推深放弃
        for cl in (-0.50, -0.25, 0.50):
            h = bp.close_hint(0.80, 1.05, close_line=cl, open_line=-0.50,
                              cell='Q2', rec_side='home')
            self.assertEqual(h['tier'], 'buy', cl)
            self.assertEqual(h['direction'], 'same', cl)
        for cl in (-0.75, -1.00):
            h = bp.close_hint(0.80, 1.05, close_line=cl, open_line=-0.50,
                              cell='Q2', rec_side='home')
            self.assertEqual(h['tier'], 'watch', cl)
            self.assertIsNone(h['direction'], cl)
            self.assertEqual(h['line_dH'], round(cl + 0.50, 2), cl)

    def test_line_filter_reverse_direction(self):
        # 反向买入（推荐主队，初盘 −0.50，g=−0.25）：只有推荐方被推深（买入方变浅）才保留
        for cl in (-0.75, -1.00):
            h = bp.close_hint(1.03, 0.78, close_line=cl, open_line=-0.50,
                              cell='Q2', rec_side='home')
            self.assertEqual(h['tier'], 'buy', cl)
            self.assertEqual(h['direction'], 'reverse', cl)
        # 盘口不动、推荐方变浅（买入方盘口更深）一律放弃
        for cl in (-0.50, -0.25, 0.25):
            h = bp.close_hint(1.03, 0.78, close_line=cl, open_line=-0.50,
                              cell='Q2', rec_side='home')
            self.assertEqual(h['tier'], 'watch', cl)
            self.assertIsNone(h['direction'], cl)

    def test_line_filter_uses_rec_side_perspective(self):
        # 推荐客队（受让方）视角：主队盘口 −0.25→−0.50 时客队受让 +0.25→+0.50 属变浅（有利）
        h = bp.close_hint(0.80, 1.05, close_line=-0.50, open_line=-0.25,
                          cell='Q1', rec_side='away')
        self.assertEqual((h['tier'], h['direction'], h['line_dH']), ('buy', 'same', 0.25))
        # 主队盘口 −0.25→0：客队受让 +0.25→0 属被推深（不利）→ 同向放弃
        h2 = bp.close_hint(0.80, 1.05, close_line=0.0, open_line=-0.25,
                           cell='Q1', rec_side='away')
        self.assertEqual((h2['tier'], h2['direction'], h2['line_dH']), ('watch', None, -0.25))
        # 推荐客队反向（改买主队）：主队盘口 −0.25→0 使客队推荐方被推深 → 保留反向（买主）
        h3 = bp.close_hint(1.03, 0.78, close_line=0.0, open_line=-0.25,
                           cell='Q1', rec_side='away')
        self.assertEqual((h3['tier'], h3['direction'], h3['line_dH']), ('buy', 'reverse', -0.25))
        # 反向但客队盘口变浅（主队盘口 −0.25→−0.50）→ 放弃
        h4 = bp.close_hint(1.03, 0.78, close_line=-0.50, open_line=-0.25,
                           cell='Q1', rec_side='away')
        self.assertEqual((h4['tier'], h4['direction']), ('watch', None))

    def test_missing_rec_side_skips_line_filter(self):
        h = bp.close_hint(0.80, 1.05, close_line=-0.75, open_line=-0.50, cell='Q2')
        self.assertEqual(h['tier'], 'buy')
        self.assertIsNone(h['line_dH'])

    def test_f0_now_allowed(self):
        # 平手盘收盘档已开放，只看水差
        h = bp.close_hint(0.80, 1.05, close_line=0.0, open_line=0.0, cell='F0', rec_side='home')
        self.assertEqual(h['tier'], 'buy')

    def test_unknown_cell_still_judged_by_gap(self):
        # 老台账没有格子编码时，按水差照样能判（不再因缺格子而一律观察）
        h = bp.close_hint(0.80, 1.05, close_line=-0.50, open_line=-0.50, cell=None, rec_side='home')
        self.assertEqual(h['tier'], 'buy')

    def test_missing_water(self):
        self.assertEqual(bp.close_hint(None, 1.00, close_line=-0.5, open_line=-0.5,
                                       cell='Q1', open_buy=0.8)['tier'], 'watch')
        self.assertEqual(bp.close_hint(0.80, None, close_line=-0.5, open_line=-0.5,
                                       cell='Q1')['tier'], 'watch')

    def test_label_uses_team_name(self):
        h = bp.close_hint(0.80, 1.10, buy_team='曼联', close_line=-0.50,
                          open_line=-0.50, cell='Q2', open_buy=0.80, rec_side='home')
        self.assertEqual(h['label'], '收盘可买 曼联')
        h2 = bp.close_hint(1.02, 0.78, buy_team='曼联', close_line=-0.25,
                           open_line=-0.50, cell='Q1', open_buy=0.80)
        self.assertEqual(h2['label'], '观察 曼联（不下注）')

    def test_close_tier_meta(self):
        self.assertEqual(bp.CLOSE_TIERS['buy']['n'], 3572)
        self.assertEqual(bp.CLOSE_TIERS['watch']['n'], 6729)
        self.assertAlmostEqual(bp.CLOSE_TIERS['buy']['wr'], 56.36)
        self.assertAlmostEqual(bp.CLOSE_TIERS['watch']['wr'], 50.46)
        self.assertEqual(bp.CLOSE_TIERS['buy']['pos'], '7/7')
        self.assertAlmostEqual(bp.CLOSE_TIERS['buy']['low'], 54.4)
        self.assertEqual(bp.CLOSE_DIRECTIONS['same']['n'], 2440)
        self.assertEqual(bp.CLOSE_DIRECTIONS['reverse']['n'], 1132)
        self.assertAlmostEqual(bp.CLOSE_DIRECTIONS['same']['wr'], 56.63)
        self.assertAlmostEqual(bp.CLOSE_DIRECTIONS['reverse']['wr'], 55.78)
        self.assertAlmostEqual(bp.CLOSE_MIN_GAP, 0.20)
        self.assertAlmostEqual(bp.CLOSE_REVERSE_MIN_GAP, 0.25)
        self.assertEqual(bp.CLOSE_VERSION, 'close-basis-v4-away-gap20-elo30')
        self.assertAlmostEqual(bp.CLOSE_AWAY_GAP_MIN, 0.20)
        self.assertAlmostEqual(bp.CLOSE_AWAY_ELO_MAX, 30.0)

    def test_whitelist_removed(self):
        self.assertFalse(hasattr(bp, 'CLOSE_ALLOW'))


@unittest.skipUnless(os.path.isdir(CACHE) and os.path.exists(os.path.join(CACHE, 'mmz4281_1920_E0.csv')),
                     '本地无七季缓存，跳过全量回放（云主机上跑）')
class FullReplayTests(unittest.TestCase):
    """全量七季回放：宽池（剔 0.75/1.25/2.00+）10,303 注 54.62%（初盘口径）。"""

    @unittest.skipUnless(bp.CLOSE_VERSION.endswith('v3-bidir25-linefilter'),
                         '规则已换版（v4 客队低水+ELO），旧口径回放数字不再适用')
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
        self.assertEqual(n, 10303)
        wr = winrate((counts['fw'], counts['hw'], counts['hl'], counts['fl']))
        self.assertAlmostEqual(wr, 54.62, places=2)
        expected = {'F0': 2269, 'Q1': 4673, 'Q2': 1796, 'Q4': 1063,
                    'Q6': 364, 'Q7': 138}
        self.assertNotIn('D8', counts)
        for code, cnt in expected.items():
            self.assertEqual(counts[code], cnt, code)


@unittest.skipUnless(os.path.isdir(CACHE) and os.path.exists(os.path.join(CACHE, 'mmz4281_1920_E0.csv')),
                     '本地无七季缓存，跳过收盘回放（云主机上跑）')
class CloseReplayTests(unittest.TestCase):
    """稳健双向收盘 + 盘口过滤七季回放（剔 2.00+）：可买 3,572 注 56.36%。"""

    @unittest.skipUnless(bp.CLOSE_VERSION.endswith('v3-bidir25-linefilter'),
                         '规则已换版（v4 客队低水+ELO），旧口径回放数字不再适用')
    def test_close_replay(self):
        import collections
        stats = {k: {s: collections.Counter() for s in SEASONS}
                 for k in ('same', 'reverse', 'watch')}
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
                                          cell=code, open_buy=ph - 1 if low_home else pa - 1,
                                          rec_side='home' if low_home else 'away')
                        kind = h['direction'] or 'watch'
                        u = settle(hg - ag + cl)
                        if not low_home:
                            u = -u
                        if kind == 'reverse':
                            u = -u
                        key = {1.0: 'fw', 0.5: 'hw', 0.0: 'push', -0.5: 'hl', -1.0: 'fl'}[u]
                        stats[kind][s][key] += 1

        def total(kind):
            return sum(stats[kind].values(), collections.Counter())

        def per_season(kind):
            return [round(winrate((c['fw'], c['hw'], c['hl'], c['fl'])), 1)
                    for c in stats[kind].values() if sum(c.values())]

        same, reverse, watch = total('same'), total('reverse'), total('watch')
        self.assertEqual(sum(same.values()), 2440)
        self.assertEqual(sum(reverse.values()), 1132)
        self.assertEqual(sum(watch.values()), 6729)
        self.assertAlmostEqual(winrate((same['fw'], same['hw'], same['hl'], same['fl'])), 56.63, places=2)
        self.assertAlmostEqual(winrate((reverse['fw'], reverse['hw'], reverse['hl'], reverse['fl'])), 55.78, places=2)
        self.assertAlmostEqual(winrate((watch['fw'], watch['hw'], watch['hl'], watch['fl'])), 50.46, places=2)
        buy = same + reverse
        self.assertEqual(sum(buy.values()), 3572)
        self.assertAlmostEqual(winrate((buy['fw'], buy['hw'], buy['hl'], buy['fl'])), 56.36, places=2)
        same_per = per_season('same')
        reverse_per = per_season('reverse')
        combined_per = []
        for s in SEASONS:
            c = stats['same'][s] + stats['reverse'][s]
            if sum(c.values()):
                combined_per.append(round(winrate((c['fw'], c['hw'], c['hl'], c['fl'])), 1))
        self.assertEqual(len(combined_per), 7)
        self.assertTrue(all(v > 50 for v in combined_per), combined_per)
        self.assertAlmostEqual(min(combined_per), 54.4, places=1)
        self.assertEqual(len(same_per), 7)
        self.assertTrue(all(v > 50 for v in same_per), same_per)
        self.assertAlmostEqual(min(same_per), 52.9, places=1)
        self.assertEqual(len(reverse_per), 7)
        self.assertTrue(all(v >= 50 for v in reverse_per), reverse_per)
        self.assertAlmostEqual(min(reverse_per), 50.0, places=1)


class GiverAndEloGateTests(unittest.TestCase):
    def test_giver_of(self):
        self.assertEqual(bp.giver_of(-0.5), 'home')
        self.assertEqual(bp.giver_of(0.75), 'away')
        self.assertIsNone(bp.giver_of(0.0))
        self.assertIsNone(bp.giver_of(None))

    def test_is_giver_low_water(self):
        self.assertTrue(bp.is_giver_low_water(-0.75, 'home'))
        self.assertFalse(bp.is_giver_low_water(-0.75, 'away'))
        self.assertTrue(bp.is_giver_low_water(1.25, 'away'))
        self.assertFalse(bp.is_giver_low_water(1.25, 'home'))
        self.assertFalse(bp.is_giver_low_water(0.0, 'home'))

    def test_elo_low_ok(self):
        self.assertTrue(bp.elo_low_ok(-20.0))
        self.assertTrue(bp.elo_low_ok('-44.8'))
        self.assertFalse(bp.elo_low_ok(-19.9))
        self.assertFalse(bp.elo_low_ok(None))
        self.assertFalse(bp.elo_low_ok(''))


if __name__ == '__main__':
    unittest.main()
