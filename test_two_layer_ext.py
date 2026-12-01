"""两步法扩展（17联赛稳定格＋排名层）单元测试。"""
import unittest

from league_pattern import (PATTERN_VERSION, TWO_LAYER_EXT, TWO_LAYER_EXT_LEAGUES,
                            evaluate_pattern, evaluate_two_layer_ext)


def ranking(home_rank=5, away_rank=8, home_played=10, away_played=10):
    return {"home_rank": home_rank, "away_rank": away_rank,
            "home_played": home_played, "away_played": away_played}


class TwoLayerExtensionTests(unittest.TestCase):
    def test_version_carries_extension(self):
        self.assertEqual(PATTERN_VERSION, "fusion-base35-two-layer-panshi-ext-v13")

    def test_zone_table_is_unique_and_balanced(self):
        keys = [(z["league"], z["tier"], z["side"]) for z in TWO_LAYER_EXT]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len({z["league"] for z in TWO_LAYER_EXT}), TWO_LAYER_EXT_LEAGUES - 6)
        self.assertEqual({z["level"] for z in TWO_LAYER_EXT}, {"S+", "A", "B"})

    def test_pol_home_hit_level_s_plus(self):
        hit = evaluate_two_layer_ext("POL", 0.0, ranking(home_rank=4, away_rank=9))
        self.assertEqual(hit["status"], "candidate")
        self.assertEqual(hit["side"], "home")
        self.assertEqual(hit["level"], "S+")
        self.assertEqual(hit["rank_advantage"], 5)

    def test_tier_mismatch_skips(self):
        self.assertEqual(evaluate_two_layer_ext("POL", -0.25, ranking())["status"], "skip")

    def test_rank_advantage_out_of_range_skips(self):
        self.assertEqual(evaluate_two_layer_ext("POL", 0.0, ranking(2, 12))["status"], "skip")
        self.assertEqual(evaluate_two_layer_ext("POL", 0.0, ranking(20, 5))["status"], "skip")

    def test_insufficient_played_skips(self):
        self.assertEqual(evaluate_two_layer_ext("POL", 0.0, ranking(home_played=2))["status"], "skip")

    def test_missing_ranking_skips(self):
        self.assertEqual(evaluate_two_layer_ext("POL", 0.0, None)["status"], "skip")

    def test_a_level_zone(self):
        hit = evaluate_two_layer_ext("I2", -0.75, ranking(home_rank=6, away_rank=10))
        self.assertEqual((hit["status"], hit["side"], hit["level"]), ("candidate", "home", "A"))

    def test_pattern_returns_extension_candidate(self):
        pattern = evaluate_pattern("POL", 0.20, 0.0, ranking=ranking())
        self.assertEqual(pattern["status"], "candidate")
        self.assertEqual(pattern["level"], "S+")
        self.assertTrue(pattern["two_layer_ext"])
        self.assertIn("两步法扩展", pattern["rule_name"])

    def test_pattern_conflict_with_panshi_skips(self):
        pattern = evaluate_pattern("SP2", -1.2, -1.0, elo_difference=200.0,
                                   home_ev=0.10, real_asian=True,
                                   ranking=ranking(home_rank=8, away_rank=12))
        self.assertEqual(pattern["status"], "skip")
        self.assertTrue(pattern.get("two_layer_ext"))

    def test_extension_ignores_odds_cap(self):
        from prediction_pipeline import ODDS_FILTER_CAP
        pattern = evaluate_pattern("SC0", -0.7, -0.75, ranking=ranking(home_rank=3, away_rank=6))
        self.assertEqual(pattern["status"], "candidate")
        self.assertTrue(pattern["two_layer_ext"])
        self.assertGreater(ODDS_FILTER_CAP, 0)


if __name__ == "__main__":
    unittest.main()
