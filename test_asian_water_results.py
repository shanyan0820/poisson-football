import unittest
from datetime import datetime, timezone

from build_asian_water_results import (build_results, freeze_item, in_inst15_scope,
                                      summarize)


TEAMS = {"主队": "Home FC", "客队": "Away FC"}


def feed_item(**changes):
    item = {
        "league": "E0", "league_cn": "英超", "date": "2026-12-06", "time": "20:00",
        "match_id": "m1", "home": "主队", "away": "客队", "line": -0.5,
        "spread": -0.20, "side": "home", "buy_water": 0.80,
        "other_water": 1.00, "rest": 7, "frozen_at": "2026-12-06 12:00",
    }
    item.update(changes)
    return item


def archive(hg=None, ag=None):
    actual = None if hg is None else {"home_goals": hg, "away_goals": ag, "date": "2026-12-06"}
    return {"matches": {"x": {
        "league_id": "E0", "home": "主队", "away": "客队",
        "home_source": "Home FC", "away_source": "Away FC",
        "kickoff_beijing": "2026-12-06T20:00:00+08:00", "actual": actual,
    }}}


class AsianWaterResultsTests(unittest.TestCase):
    def test_pending_pick_is_frozen_before_result(self):
        result = build_results({"generated_at": "2026-12-06T12:00:00+08:00", "items": [feed_item()]},
                               archive(), team_en=TEAMS)
        self.assertEqual(result["summary"]["recommended"], 1)
        self.assertEqual(result["summary"]["pending"], 1)
        self.assertIsNone(result["items"][0]["result"])

    def test_home_win_uses_frozen_buy_water(self):
        result = build_results({"items": [feed_item()]}, archive(2, 0), team_en=TEAMS)
        row = result["items"][0]
        self.assertEqual(row["result"], "full_win")
        self.assertAlmostEqual(row["profit"], 0.80)
        self.assertEqual(result["summary"]["effective_win_rate"], 100.0)

    def test_away_side_settles_opposite_direction(self):
        pick = feed_item(side="away", line=-0.5, buy_water=0.79)
        result = build_results({"items": [pick]}, archive(1, 1), team_en=TEAMS)
        self.assertEqual(result["items"][0]["result"], "full_win")
        self.assertAlmostEqual(result["items"][0]["profit"], 0.79)

    def test_push_excluded_from_effective_rate(self):
        rows = [
            {"result": "full_win", "profit": 0.8},
            {"result": "push", "profit": 0.0},
            {"result": "full_loss", "profit": -1.0},
        ]
        summary = summarize(rows)
        self.assertEqual(summary["settled"], 3)
        self.assertEqual(summary["effective_win_rate"], 50.0)

    def test_settled_ledger_row_is_never_rewritten(self):
        # 已结算的历史行固定不动（旧价格、旧方向都保留）
        old = freeze_item(feed_item(), "2026-12-06T12:00:00+08:00")
        old["result"], old["profit"] = "full_win", 0.80
        changed = feed_item(buy_water=0.50, side="away")
        result = build_results({"items": [changed]}, archive(), {"items": [old]}, TEAMS)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["buy_water"], 0.80)
        self.assertEqual(result["items"][0]["side"], "home")
        self.assertEqual(result["items"][0]["result"], "full_win")

    def test_pending_row_is_refreshed_by_new_feed(self):
        # 未结算的旧推荐：新一次采集给出同一场的新判定时以新判定为准
        old = freeze_item(feed_item(), "2026-12-06T12:00:00+08:00")
        changed = feed_item(buy_water=0.50, side="away")
        result = build_results({"items": [changed]}, archive(), {"items": [old]}, TEAMS)
        self.assertEqual(result["items"][0]["buy_water"], 0.50)
        self.assertEqual(result["items"][0]["side"], "away")

    def test_turkiye_never_enters_live_ledger(self):
        # 两步法只做 15 个联赛，土超一律只观察
        for side, bw in (("home", 0.99), ("away", 0.75)):
            with self.assertRaises(ValueError):
                freeze_item(feed_item(league="T1", side=side, buy_water=bw, other_water=1.00), "")

    def test_espn_prefix_names_still_settle(self):
        archive_data = archive(3, 2)
        archive_data["matches"]["x"]["home_source"] = "Go Ahead Eagles"
        item = feed_item(home="前进之鹰", line=1.25, side="home", buy_water=0.81, other_water=1.02)
        teams = {"主队": "Home FC", "客队": "Away FC", "前进之鹰": "Go Ahead Eagles", "特温特": "Twente"}
        item["league"] = "N1"; item["away"] = "特温特"
        archive_data["matches"]["x"]["league_id"] = "N1"
        archive_data["matches"]["x"]["away_source"] = "Twente"
        archive_data["matches"]["x"]["league_id"] = "N1"
        result = build_results({"items": [item]}, archive_data, team_en=teams)
        self.assertEqual(result["items"][0]["result"], "full_win")

    def test_postponed_match_is_marked_not_settled(self):
        archive_data = archive()
        archive_data["matches"]["x"]["result_status"] = "postponed"
        result = build_results({"items": [feed_item()]}, archive_data, team_en=TEAMS)
        row = result["items"][0]
        self.assertIsNone(row["result"])
        self.assertEqual(row["status_note"], "postponed")
    def test_chinese_alias_variant_settles_lommel(self):
        pick = feed_item(league="B1", home="洛默尔", away="拉路维尔", date="2026-12-20",
                         line=0.25, side="home")
        arch = archive(3, 3)
        arch["matches"]["x"].update({
            "league_id": "B1", "home": "洛默尔", "away": "拉卢维耶尔",
            "home_source": "Lommel SK", "away_source": "RAAL La Louviere",
            "kickoff_beijing": "2026-12-20T03:45:00+08:00",
            "actual": {"home_goals": 3, "away_goals": 3, "date": "2026-12-20"},
        })
        result = build_results({"items": [pick]}, arch, team_en={})
        self.assertEqual(result["items"][0]["result"], "half_win")
        self.assertEqual(result["summary"]["settled"], 1)

    def test_reverse_close_settles_opponent_not_open_side(self):
        pick = feed_item(final={
            "status": "ready", "settle": "close", "tier": "buy", "direction": "reverse",
            "side": "away", "origin_side": "home", "line": -0.75,
            "buy_water": 0.78, "other_water": 1.03,
            "home_water": 1.03, "away_water": 0.78, "close_gap": 0.25,
            "close_version": "close-basis-v4-away-gap20-elo30", "away_elo_diff": -50.0,
        })
        result = build_results({"items": [pick]}, archive(2, 0), team_en=TEAMS)
        row = result["items"][0]
        self.assertEqual(row["basis"], "open")
        self.assertEqual(row["result"], "full_win")
        self.assertEqual(row["close_tier"], "buy")
        self.assertEqual(row["close_direction"], "reverse")
        self.assertEqual(row["close_side"], "away")
        self.assertEqual(row["close_result"], "full_loss")
        self.assertAlmostEqual(row["close_water"], 0.78)
        self.assertEqual(result["close_basis"]["version"], "close-basis-v4-away-gap20-elo30")
        self.assertEqual(result["close_basis"]["by_direction"]["reverse"]["n"], 1)

    def test_same_close_keeps_open_side(self):
        pick = feed_item(final={
            "status": "ready", "settle": "close", "tier": "buy", "direction": "same",
            "side": "home", "origin_side": "home", "line": -0.5,
            "buy_water": 0.80, "other_water": 1.00,
            "home_water": 0.80, "away_water": 1.00, "close_gap": 0.20,
        })
        result = build_results({"items": [pick]}, archive(2, 0), team_en=TEAMS)
        row = result["items"][0]
        self.assertEqual(row["close_direction"], "same")
        self.assertEqual(row["close_side"], "home")
        self.assertEqual(row["close_result"], "full_win")
        self.assertAlmostEqual(row["close_profit"], 0.80)


class ExcludedLineTests(unittest.TestCase):
    """2027-01-01 起盘口一刀不剔：0.75 / 1.25 / 2.00 及以上都要计进台账成绩。"""

    def _run(self, **changes):
        pick = feed_item(**changes)
        feed = {"generated_at": "2026-12-06T12:00:00+08:00", "items": [pick]}
        return build_results(feed, archive(2, 0), team_en=TEAMS)

    def test_quarter_and_three_quarter_lines_are_kept(self):
        for line in (0.75, -0.75, 1.25, -1.25):
            result = self._run(line=line, rule={"code": "Q3"})
            self.assertEqual(result["summary"]["recommended"], 1, line)
            self.assertEqual(len(result["items"]), 1, line)

    def test_deep_lines_are_kept(self):
        for line in (2.0, -2.0, 2.25, -2.5, 3.25, -3.5):
            result = self._run(line=line, rule={"code": "Q8"})
            self.assertEqual(result["summary"]["recommended"], 1, line)
            self.assertEqual(len(result["items"]), 1, line)

    def test_regular_line_is_kept(self):
        result = self._run(line=-0.5, rule={"code": "Q2"})
        self.assertEqual(result["summary"]["recommended"], 1)
        self.assertEqual(result["items"][0]["result"], "full_win")

    def test_legacy_row_without_rule_is_kept(self):
        result = self._run(line=0.75, rule=None)
        self.assertEqual(result["summary"]["recommended"], 1)
        self.assertEqual(result["items"][0]["rule_version"], "v1-legacy")


class Inst15ScopeTests(unittest.TestCase):
    """02 区（首页本年度模型赛后统计）只认现行 v5 两门槛都过的买进场次。"""

    def row(self, **kw):
        item = {"close_version": "inst15-basis-v1", "close_tier": "buy",
                "close_result": "full_win", "line": 0.5, "side": "home", "elo_diff": -44.8}
        item.update(kw)
        return item

    def test_plain_pick_is_in_scope(self):
        self.assertTrue(in_inst15_scope(self.row()))

    def test_watch_tier_is_out(self):
        self.assertFalse(in_inst15_scope(self.row(close_tier="watch")))

    def test_unsettled_is_out(self):
        self.assertFalse(in_inst15_scope(self.row(close_result=None)))

    def test_old_close_basis_is_out(self):
        self.assertFalse(in_inst15_scope(self.row(close_version="close-basis-v4-away-gap20-elo30")))

    def test_giver_low_water_is_out(self):
        # 主队让球（负盘）且买的是主队 = 低水方是让球方
        self.assertFalse(in_inst15_scope(self.row(line=-0.75, side="home")))
        # 客队让球（正盘）且买的是客队
        self.assertFalse(in_inst15_scope(self.row(line=0.75, side="away")))
        # 平手盘没有让球方，照收
        self.assertTrue(in_inst15_scope(self.row(line=0.0, side="home")))

    def test_elo_threshold(self):
        self.assertTrue(in_inst15_scope(self.row(elo_diff=-20.0)))
        self.assertFalse(in_inst15_scope(self.row(elo_diff=-19.9)))
        self.assertFalse(in_inst15_scope(self.row(elo_diff=12.3)))
        self.assertFalse(in_inst15_scope(self.row(elo_diff=None)))
        self.assertFalse(in_inst15_scope(self.row(elo_diff="")))


if __name__ == '__main__':

    unittest.main()
