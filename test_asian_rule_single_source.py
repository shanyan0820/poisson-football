"""防止"规则改在模块里、判定却写在采集器里"再次发生。

历史事故：改 asian_water_rules.py 的区间上限和盘口分支后，fetch_yapan.py
里另抄的一份硬编码仍是旧值，页面数字变了、真实推荐没变，且连续几天无人发现。
"""
import unittest
from pathlib import Path

import asian_water_rules as rules
import fetch_yapan as fy


class RuleSingleSourceTest(unittest.TestCase):
    def test_collector_uses_rule_module_constants(self):
        self.assertEqual(fy.AW_LO, rules.LO)
        self.assertEqual(fy.AW_HI, rules.HI)
        self.assertEqual(fy.AW_REST_MAX, rules.REST_MAX)
        self.assertEqual(fy.AW_EPS, rules.EPS)

    def test_collector_line_branch_matches_rules(self):
        for line in (-2.0, -1.0, -0.75, -0.5, -0.25, 0.0, 0.25, 0.5, 0.75, 1.0):
            self.assertEqual(fy.aw_line_ok(line), rules.line_ok(line), line)

    def test_no_hardcoded_band_in_collector(self):
        src = Path(fy.__file__).read_text(encoding="utf-8")
        for token in ("<= 0.40", "<=0.40", ">= 0.625", ">=0.625", "0.75) > 1e-9"):
            self.assertNotIn(token, src, f"采集器里又出现了硬编码阈值：{token}")

    def test_band_boundary_is_045(self):
        self.assertAlmostEqual(rules.HI, 0.45)
        self.assertAlmostEqual(rules.LO, 0.20)
        self.assertTrue(rules.line_ok(-0.75))     # 主让 0.75 放行
        self.assertTrue(rules.line_ok(0.50))      # 客让 0.50 放行
        self.assertTrue(rules.line_ok(0.25))      # 客让 0.25 放行（0.25 档买受让方）

    def test_quarter_judge_buys_underdog(self):
        """0.25 档方向固定为受让方，不看水位高低。"""
        # 主让 0.25，主队低水 -> 仍买客队（受让方）
        v = rules.judge('E0', -0.25, 1.81, 2.02, None)
        self.assertEqual(v.status, 'ok')
        self.assertEqual(v.side, 'away')
        # 客让 0.25，客队低水 -> 仍买主队（受让方）
        v = rules.judge('E0', 0.25, 2.02, 1.81, None)
        self.assertEqual(v.status, 'ok')
        self.assertEqual(v.side, 'home')
        # 主让 0.5 不受影响，仍买低水方
        v = rules.judge('E0', -0.5, 1.81, 2.02, None)
        self.assertEqual(v.side, 'home')


if __name__ == "__main__":
    unittest.main()
