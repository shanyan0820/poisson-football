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
        self.assertEqual(set(d["detail"]), {"S+", "A"})

    def test_detail_consistent_with_summary(self):
        for level, block in (("S+", self.d["two_layer"]), ("A", self.d["net_goal"])):
            rows = self.d["detail"][level]
            self.assertEqual(len(rows), block["n"], level)
            self.assertAlmostEqual(sum(r["profit"] for r in rows), block["unit_profit"], places=2)
            for r in rows:
                self.assertEqual(r["level"], level)
                self.assertGreaterEqual(r["date"], "2026-07-01")
                self.assertLessEqual(r["date"], self.d["cutoff"])
                self.assertIn(r["side"], ("home", "away"))
                self.assertIn(r["result"], ("full_win", "half_win", "push", "half_loss", "full_loss"))
                self.assertLessEqual(r["profit"], 2.5)
                self.assertGreaterEqual(r["profit"], -1)

    def test_two_rules_stay_separate(self):
        rows = self.d["detail"]["S+"] + self.d["detail"]["A"]
        self.assertTrue(any(r["source"] == "two_layer" for r in rows))
        self.assertTrue(any(r["source"] == "net_goal" for r in rows))
        for r in self.d["detail"]["S+"]:
            self.assertEqual(r["source"], "two_layer")
        for r in self.d["detail"]["A"]:
            self.assertEqual(r["source"], "net_goal")


if __name__ == "__main__":
    unittest.main()
