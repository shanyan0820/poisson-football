"""防止"规则改在模块里、判定却写在采集器里"再次发生。

历史事故：改 asian_water_rules.py 的区间上限和盘口分支后，fetch_yapan.py
里另抄的一份硬编码仍是旧值，页面数字变了、真实推荐没变，且连续几天无人发现。
2026-12-14 起推荐口径切换为底池：初盘判定只允许来自 base_pool_rules.judge。
2026-12-20 起为宽池 v4；收盘升级为稳健双向版（同向≥0.20、反向≤−0.25改买对方）。
"""
import unittest
from pathlib import Path

import base_pool_rules as B
import fetch_yapan as fy
import two_step_rules as T


class RuleSingleSourceTest(unittest.TestCase):
    def test_collector_delegates_to_pool_judge(self):
        src = Path(fy.__file__).read_text(encoding="utf-8")
        self.assertIn("from base_pool_rules import judge as pool_judge", src)
        self.assertIn("pool_judge(", src)
        self.assertNotIn("ts_judge(", src)

    def test_pool_shape_v4(self):
        # 2027-01-01 起盘口一刀不剔：任意盘口都有编码，剔除表为空
        self.assertIn('F0', B.POOL_CODES)
        self.assertIn('Q3', B.POOL_CODES)      # 0.75
        self.assertIn('Q5', B.POOL_CODES)      # 1.25
        self.assertIn('Q8', B.POOL_CODES)      # 2.00
        self.assertEqual(B.POOL_CELLS['F0']['n'], 2269)
        self.assertEqual(B.POOL_STATS['n'], 12251)
        self.assertEqual(B.EXCLUDE_Q, ())
        self.assertFalse(B.line_excluded(2.0))
        self.assertFalse(B.line_excluded(0.75))
        self.assertAlmostEqual(B.SHALLOW_SP, 0.20)
        self.assertAlmostEqual(B.CLOSE_MIN_GAP, 0.20)
        self.assertAlmostEqual(B.CLOSE_REVERSE_MIN_GAP, 0.25)
        self.assertAlmostEqual(B.CLOSE_AWAY_GAP_MIN, 0.20)
        self.assertAlmostEqual(B.CLOSE_AWAY_ELO_MAX, 30.0)
        self.assertEqual(B.CLOSE_VERSION, 'close-basis-v4-away-gap20-elo30')
        self.assertNotIn('T1', B.LEAGUE_ALLOWED)
        self.assertEqual(len(B.LEAGUE_ALLOWED), 15)

    def test_no_hardcoded_band_in_collector(self):
        src = Path(fy.__file__).read_text(encoding="utf-8")
        for token in ("<= 0.40", "<=0.40", ">= 0.625", ">=0.625", "0.75) > 1e-9"):
            self.assertNotIn(token, src, f"采集器里又出现了硬编码阈值：{token}")

    def test_pool_shape(self):
        # 23 条候选池 + 水差下限 0.10 + 15 联赛（土超不进）
        self.assertEqual(len(T.RULES23), 23)
        self.assertAlmostEqual(T.SP_MIN, 0.10)
        self.assertNotIn('T1', T.LEAGUES15)
        self.assertEqual(len(T.LEAGUES15), 15)

    def test_quarter_band_buys_low_water(self):
        """0.25 档不再是固定买受让方，改按 23 条分段、买低水方。"""
        # 主让 0.25、主队低水、水差 0.21 -> 规则 2，买主
        v = T.judge('E0', -0.25, 1.78, 2.07)
        self.assertEqual(v['status'], 'ok')
        self.assertEqual(v['rule'], 2)
        self.assertEqual(v['side'], 'home')
        # 客让 0.25、客队低水、水差 0.21 -> 规则 4，买客
        v = T.judge('E0', 0.25, 2.02, 1.81)
        self.assertEqual(v['rule'], 4)
        self.assertEqual(v['side'], 'away')
        # 主让 0.25 受方低水、水差 0.30 -> 规则 1，买客
        v = T.judge('E0', -0.25, 1.40, 1.10)
        self.assertEqual(v['rule'], 1)
        self.assertEqual(v['side'], 'away')

    def test_flat_and_other_league_rejected(self):
        self.assertEqual(T.judge('E0', 0.0, 1.81, 2.02)['status'], 'no_line')
        self.assertEqual(T.judge('T1', -0.5, 1.81, 2.02)['status'], 'league')


if __name__ == "__main__":
    unittest.main()
