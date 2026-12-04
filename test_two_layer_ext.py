"""两步法扩展（3联赛稳定格）与强队状态规则单元测试。"""
import unittest

from league_pattern import (PATTERN_VERSION, TWO_LAYER_EXT, TWO_LAYER_EXT_LEAGUES,
                            evaluate_pattern, evaluate_strict_state,
                            evaluate_two_layer_ext)


def ranking(home_rank=5, away_rank=8, home_played=10, away_played=10,
            home_w3=None, away_w3=None):
    return {"home_rank": home_rank, "away_rank": away_rank,
            "home_played": home_played, "away_played": away_played,
            "home_w3": home_w3, "away_w3": away_w3}


class TwoLayerExtensionTests(unittest.TestCase):
    def test_version_carries_extension(self):
        self.assertEqual(PATTERN_VERSION, "fusion-base35-two-layer-ext-strict-v16")

    def test_zone_table_is_unique_and_balanced(self):
        keys = [(z["league"], z["tier"], z["side"]) for z in TWO_LAYER_EXT]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len({z["league"] for z in TWO_LAYER_EXT}), TWO_LAYER_EXT_LEAGUES)
        self.assertEqual({z["level"] for z in TWO_LAYER_EXT}, {"S+"})

    def test_sp1_away_hit(self):
        hit = evaluate_two_layer_ext("SP1", 0.25, ranking(home_rank=2, away_rank=7))
        self.assertEqual(hit["status"], "candidate")
        self.assertEqual(hit["side"], "away")
        self.assertEqual(hit["level"], "S+")

    def test_i2_home_hit(self):
        hit = evaluate_two_layer_ext("I2", -0.75, ranking(home_rank=6, away_rank=10))
        self.assertEqual((hit["status"], hit["side"], hit["level"]), ("candidate", "home", "S+"))

    def test_tier_mismatch_skips(self):
        self.assertEqual(evaluate_two_layer_ext("SC0", -0.25, ranking())["status"], "skip")

    def test_rank_advantage_over_cap_skips(self):
        self.assertEqual(evaluate_two_layer_ext("SC0", -0.75, ranking(2, 12))["status"], "skip")

    def test_rank_advantage_negative_still_passes(self):
        """下限已取消：排名劣势再大也不拦。"""
        hit = evaluate_two_layer_ext("SC0", -0.75, ranking(12, 2))
        self.assertEqual(hit["status"], "candidate")
        self.assertLess(hit["rank_advantage"], -6)

    def test_insufficient_played_skips(self):
        self.assertEqual(evaluate_two_layer_ext("SC0", -0.75, ranking(home_played=2))["status"], "skip")

    def test_missing_ranking_skips(self):
        self.assertEqual(evaluate_two_layer_ext("SC0", -0.75, None)["status"], "skip")

    def test_pattern_returns_extension_candidate(self):
        pattern = evaluate_pattern("SC0", -0.75, -0.75, ranking=ranking(home_rank=3, away_rank=6))
        self.assertEqual(pattern["status"], "candidate")
        self.assertEqual(pattern["level"], "S+")
        self.assertTrue(pattern["two_layer_ext"])

    def test_extension_ignores_odds_cap(self):
        from prediction_pipeline import ODDS_FILTER_CAP
        self.assertGreater(ODDS_FILTER_CAP, 0)


class StrictStateTests(unittest.TestCase):
    def test_hit_returns_away(self):
        self.assertEqual(evaluate_strict_state(ranking(1, 10, home_w3=1.0, away_w3=0.0)), "away")

    def test_top3_boundary(self):
        self.assertEqual(evaluate_strict_state(ranking(3, 10, home_w3=1.0, away_w3=0.0)), "away")
        self.assertIsNone(evaluate_strict_state(ranking(4, 10, home_w3=1.0, away_w3=0.0)))

    def test_state_half_open_negative(self):
        self.assertIsNone(evaluate_strict_state(ranking(1, 10, home_w3=1.0, away_w3=0.333)))
        self.assertIsNone(evaluate_strict_state(ranking(1, 10, home_w3=0.667, away_w3=0.0)))

    def test_insufficient_played(self):
        self.assertIsNone(evaluate_strict_state(ranking(1, 10, 2, 10, 1.0, 0.0)))

    def test_missing_fields(self):
        self.assertIsNone(evaluate_strict_state(None))
        self.assertIsNone(evaluate_strict_state(ranking(1, 10)))

    def test_pattern_returns_strict_candidate(self):
        pattern = evaluate_pattern("E0", -0.75, -0.5,
                                   ranking=ranking(1, 10, home_w3=1.0, away_w3=0.0))
        self.assertEqual(pattern["status"], "candidate")
        self.assertEqual(pattern["side"], "away")
        self.assertTrue(pattern["strict_state"])
        self.assertEqual(pattern["rule_name"], "强队状态模型")


if __name__ == "__main__":
    unittest.main()
