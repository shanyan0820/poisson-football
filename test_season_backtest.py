import json
from pathlib import Path
import unittest

DATA = Path(__file__).with_name("data") / "season_backtest_2627.json"


class SeasonBacktestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = json.loads(DATA.read_text(encoding="utf-8"))

    def test_structure(self):
        d = self.d
        self.assertEqual(d["season"], "2026-27")
        self.assertGreater(d["matches"], 3000)
        self.assertEqual(d["no_line"], 0)
        self.assertRegex(d["cutoff"], r"^2026-\d\d-\d\d$")
        self.assertIsInstance(d["detail"], list)
        self.assertIn("pool", d)
        self.assertNotIn("two_layer", d)
        self.assertNotIn("net_goal", d)

    def test_detail_consistent_with_summary(self):
        d = self.d
        rows = d["detail"]
        block = d["pool"]
        self.assertEqual(len(rows), block["n"])
        self.assertAlmostEqual(sum(r["profit"] for r in rows), block["unit_profit"], delta=0.006)
        keys = set()
        for r in rows:
            self.assertGreaterEqual(r["date"], "2026-07-01")
            self.assertLessEqual(r["date"], d["cutoff"])
            self.assertIn(r["side"], ("home", "away"))
            self.assertIn(r["result"], ("full_win", "half_win", "push", "half_loss", "full_loss"))
            self.assertLessEqual(r["profit"], 2.5)
            self.assertGreaterEqual(r["profit"], -1)
            self.assertIsInstance(r["sources"], list)
            self.assertTrue(r["sources"])
            # 同一场比赛只出现一次（池内去重）
            self.assertNotIn((r["date"], r["league_id"], r["home"], r["away"]), keys)
            keys.add((r["date"], r["league_id"], r["home"], r["away"]))

    def test_pool_merges_all_rules(self):
        rows = self.d["detail"]
        flat = [s for r in rows for s in r["sources"]]
        self.assertTrue(any("双层筛选" in s for s in flat))
        self.assertTrue(any("强队状态" in s for s in flat))


if __name__ == "__main__":
    unittest.main()
