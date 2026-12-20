import unittest
from datetime import datetime, timezone

from panshi import (ELO_CONFIG, RULE_ID, build_elo_maps, evaluate_panshi, freeze_elo)
from league_pattern import evaluate_pattern


def hit(**kw):
    base = dict(model_handicap=-1.3, institution_line=-1.0, home_ev=.08,
                elo_difference=200.0, real_asian=True)
    base.update(kw)
    return evaluate_panshi(**base)


class PanshiRuleTests(unittest.TestCase):
    def test_rule_identity_and_backtest_numbers(self):
        result = hit()
        self.assertEqual(result["rule_id"], RULE_ID)
        self.assertEqual(result["side"], "home")
        self.assertEqual(result["level"], "S+")
        self.assertEqual(result["n_all"], 236)
        self.assertAlmostEqual(result["wr_all"], 0.5949, places=4)
        self.assertAlmostEqual(result["roi_all"], 0.1506, places=4)

    def test_four_conditions_are_all_required(self):
        self.assertIsNone(hit(model_handicap=-0.9))
        self.assertIsNone(hit(elo_difference=149.0))
        self.assertIsNone(hit(home_ev=.04))
        self.assertIsNone(hit(institution_line=-0.4))   # 模型-机构=-0.9，超过 -0.5 上限
        self.assertIsNone(hit(real_asian=False))

    def test_model_institution_gap_must_stay_inside_half_goal(self):
        self.assertIsNotNone(hit(model_handicap=-1.0, institution_line=-1.25))
        self.assertIsNone(hit(model_handicap=-1.6, institution_line=-0.5))

    def test_missing_value_never_triggers(self):
        self.assertIsNone(hit(elo_difference=None))
        self.assertIsNone(hit(home_ev=None))

    def test_elo_map_freezes_before_kickoff_only(self):
        league = {"id": "T1", "matches": [
            {"date": "2026-08-01", "home_source": "A", "away_source": "B",
             "home_goals": 3, "away_goals": 0},
            {"date": "2026-08-08", "home_source": "A", "away_source": "C",
             "home_goals": 1, "away_goals": 0},
        ]}
        feature_map = build_elo_maps({"leagues": [league]}, {"leagues": {}})["T1"]
        record = {"kickoff_utc": "2026-08-08T18:00:00+00:00"}
        fixture = {"home_source": "A", "away_source": "C", "source_date": "2026-08-08"}
        freeze_elo(record, fixture, feature_map, datetime(2026, 8, 1, tzinfo=timezone.utc))
        self.assertIn("elo_difference", record)
        self.assertGreater(record["elo_difference"], 0)
        late = {"kickoff_utc": "2026-08-08T18:00:00+00:00"}
        freeze_elo(late, fixture, feature_map, datetime(2026, 8, 9, tzinfo=timezone.utc))
        self.assertNotIn("elo_difference", late)

    def test_elo_config_unchanged(self):
        self.assertEqual(ELO_CONFIG, {"start": 1500.0, "home_advantage": 60.0, "K": 20.0})


class PanshiMergeTests(unittest.TestCase):
    """磐石合并线上是关闭状态（PANSHI_ENABLED=False）。

    合并逻辑本身仍需回归，因此这里显式打开开关；关闭时不出信号的线上
    契约由 test_panshi_disabled_by_default 覆盖。
    """

    def setUp(self):
        import league_pattern
        self.lp = league_pattern
        self._panshi = league_pattern.PANSHI_ENABLED
        self._base = league_pattern.BASE_RULES_ENABLED
        league_pattern.PANSHI_ENABLED = True

    def tearDown(self):
        self.lp.PANSHI_ENABLED = self._panshi
        self.lp.BASE_RULES_ENABLED = self._base

    def test_panshi_disabled_by_default_returns_no_signal(self):
        self.lp.PANSHI_ENABLED = False
        pattern = evaluate_pattern("E1", -1.3, -1.0, elo_difference=200.0,
                                   home_ev=.08, real_asian=True)
        self.assertFalse(pattern.get("panshi_hit"))
        self.assertNotEqual(pattern.get("level"), "S+")

    def test_panshi_upgrades_pattern_to_s_plus(self):
        pattern = evaluate_pattern("E1", -1.3, -1.0, elo_difference=200.0,
                                   home_ev=.08, real_asian=True)
        self.assertEqual(pattern["level"], "S+")
        self.assertTrue(pattern["panshi_hit"])
        self.assertEqual(pattern["side"], "home")
        self.assertEqual(pattern["confirmation_count"], 4)
        self.assertEqual(pattern["n_all"], 236)

    def test_panshi_skips_when_base_rules_point_opposite(self):
        import league_pattern
        fake = {"id": "ZZ|away", "league": "ZZ", "kind": "model", "side": "away",
                "params": {"m": -2.0}, "wr": 52.0, "n": 100, "roi": 1.0}
        league_pattern.BY_LEAGUE["ZZ"] = [fake]
        league_pattern.BASE_RULES_ENABLED = True
        try:
            conflict = evaluate_pattern("ZZ", -1.3, -1.0, elo_difference=200.0,
                                        home_ev=.08, real_asian=True)
        finally:
            league_pattern.BY_LEAGUE.pop("ZZ", None)
            league_pattern.BASE_RULES_ENABLED = False
        self.assertEqual(conflict["status"], "skip")
        self.assertTrue(conflict.get("panshi_hit"))
        self.assertIn("反向冲突", conflict["reason"])

    def test_without_panshi_base_rules_still_grade_ab(self):
        pattern = evaluate_pattern("E1", -0.5, -0.5, elo_difference=20.0,
                                   home_ev=.02, real_asian=True)
        self.assertFalse(pattern.get("panshi_hit"))
        self.assertIn(pattern.get("level"), (None, "A", "B"))


if __name__ == "__main__":
    unittest.main()
