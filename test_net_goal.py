"""净胜球规则（NG-Mismatch）单元测试。"""
import unittest

import league_pattern as lp


def ranking(played=12, gd_home=0.0, gd_away=0.0, home_rank=5, away_rank=5):
    return {"home_played": played, "away_played": played,
            "home_gd_pg": gd_home, "away_gd_pg": gd_away,
            "home_rank": home_rank, "away_rank": away_rank}


class NetGoalBucketTest(unittest.TestCase):
    def test_bucket_boundaries(self):
        self.assertEqual(lp.net_goal_bucket(-0.51), 0)
        self.assertEqual(lp.net_goal_bucket(-0.5), 1)
        self.assertEqual(lp.net_goal_bucket(-0.01), 1)
        self.assertEqual(lp.net_goal_bucket(0.0), 2)
        self.assertEqual(lp.net_goal_bucket(0.49), 2)
        self.assertEqual(lp.net_goal_bucket(0.5), 3)
        self.assertEqual(lp.net_goal_bucket(0.99), 3)
        self.assertEqual(lp.net_goal_bucket(1.0), 4)

    def test_zone_table_shape(self):
        self.assertEqual(len(lp.NG_ZONES), 7)
        self.assertEqual(len(lp.NG_LEAGUES), 16)
        for (tier, bucket), zone in lp.NG_ZONES.items():
            self.assertIn(zone["side"], ("home", "away"))
            self.assertIn(bucket, (0, 1, 2, 3, 4))


class EvaluateNetGoalTest(unittest.TestCase):
    """净胜球规则线上是关闭状态（NG_ENABLED=False）。

    这些用例验证规则本身的判定逻辑，因此显式打开开关再跑；关闭时返回 skip
    的线上契约由 DisabledByDefaultTest 单独覆盖。
    """

    def setUp(self):
        self._enabled = lp.NG_ENABLED
        lp.NG_ENABLED = True

    def tearDown(self):
        lp.NG_ENABLED = self._enabled

    def test_hit_let15_away(self):
        # 档 -6（让1.5）× 净胜球差>1 → 买客
        r = lp.evaluate_net_goal("T1", -1.5, ranking(gd_home=1.5, gd_away=0.1))
        self.assertEqual(r["status"], "candidate")
        self.assertTrue(r["matched"])
        self.assertEqual(r["side"], "away")
        self.assertEqual(r["tier"], -6)
        self.assertEqual(r["bucket"], 4)
        self.assertEqual(r["level"], "A")
        self.assertIn("让1.5买客", r["rule_name"])

    def test_hit_level_away(self):
        # 档 0（平手）× 净胜球 0~0.5 → 买客
        r = lp.evaluate_net_goal("E0", 0.0, ranking(gd_home=0.2, gd_away=0.0))
        self.assertEqual(r["status"], "candidate")
        self.assertEqual(r["side"], "away")
        self.assertEqual(r["bucket"], 2)

    def test_hit_minus3_home(self):
        # 档 -3（让0.75）× 净胜球 0~0.5 → 买主
        r = lp.evaluate_net_goal("D1", -0.75, ranking(gd_home=0.4, gd_away=0.1))
        self.assertEqual(r["status"], "candidate")
        self.assertEqual(r["side"], "home")

    def test_reject_under_10_rounds(self):
        r = lp.evaluate_net_goal("T1", -1.5, ranking(played=9, gd_home=1.5, gd_away=0.1))
        self.assertEqual(r["status"], "skip")
        self.assertFalse(r["matched"])
        self.assertIn("不足10轮", r["reason"])

    def test_reject_league_outside_16(self):
        r = lp.evaluate_net_goal("POL", -1.5, ranking(gd_home=1.5, gd_away=0.1))
        self.assertEqual(r["status"], "skip")
        self.assertIn("16个联赛", r["reason"])

    def test_reject_missing_line(self):
        r = lp.evaluate_net_goal("T1", None, ranking(gd_home=1.5, gd_away=0.1))
        self.assertEqual(r["status"], "skip")

    def test_reject_missing_ranking(self):
        r = lp.evaluate_net_goal("T1", -1.5, None)
        self.assertEqual(r["status"], "skip")
        self.assertIn("积分榜", r["reason"])

    def test_reject_missing_goal_data(self):
        rk = ranking()
        rk["home_gd_pg"] = None
        r = lp.evaluate_net_goal("T1", -1.5, rk)
        self.assertEqual(r["status"], "skip")
        self.assertIn("进失球", r["reason"])

    def test_reject_unmatched_cell(self):
        # 档 -1.5 精确档为 -6；构造一个不在表里的组合
        r = lp.evaluate_net_goal("T1", -2.0, ranking(gd_home=1.5, gd_away=0.1))
        self.assertEqual(r["status"], "skip")
        self.assertFalse(r["matched"])

    def test_exact_tier_only(self):
        # 档位必须精确：-1.375 四舍五入到 -6（-5.5→-6），-1.25 会落到 -5，不命中
        r1 = lp.evaluate_net_goal("T1", -1.375, ranking(gd_home=1.5, gd_away=0.1))
        r2 = lp.evaluate_net_goal("T1", -1.25, ranking(gd_home=1.5, gd_away=0.1))
        self.assertEqual(r1["status"], "candidate")
        self.assertEqual(r2["status"], "skip")

    def test_reason_contains_numbers(self):
        r = lp.evaluate_net_goal("F1", -1.0, ranking(gd_home=0.7, gd_away=0.2, played=15))
        self.assertEqual(r["status"], "candidate")
        self.assertIn("15轮", r["reason"])
        self.assertIn("ROI", r["reason"])


class DisabledByDefaultTest(unittest.TestCase):
    """线上默认关闭：任何输入都不出推荐，并给出下线说明。"""

    def test_disabled_always_skips(self):
        self.assertFalse(lp.NG_ENABLED)
        r = lp.evaluate_net_goal("T1", -1.5, ranking(gd_home=1.5, gd_away=0.1))
        self.assertEqual(r["status"], "skip")
        self.assertFalse(r["matched"])
        self.assertIsNone(r["side"])
        self.assertIn("已下线", r["reason"])


if __name__ == "__main__":
    unittest.main()
