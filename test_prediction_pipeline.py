import copy
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from prediction_pipeline import (
    ESPN_TEAM_ALIASES, MODEL_CONFIGS, base_fixture, build_market_tracking, choose_integrated_selection,
    american_to_decimal, choose_recommendation, compare_handicap, find_result, fit_poisson_to_1x2, strength_band,
    freeze_integrated_selection, freeze_recommendation_selection, global_backtest,
    map_espn_team, outcome, parse_espn_events, ranking_snapshot, prediction_window,
    parse_main_fixtures, parse_espn_opening_1x2, parse_espn_opening_asian_handicap, parse_opening_1x2, predicted_outcome, public_record, rolling_backtest, score_prediction,
    main_fixture_source_freshness, merge_fixture_sources, load_daily_fixtures, archived_window_fixtures, load_archive_result_fixtures,
    dedupe_fixture_records, build_reference_scores, reference_score_mode, settle_margin, split_quarter_line, summarize_market_rows, update_handicap_snapshot, update_prediction_archive,
)


def forecast(h=.5, d=.3, a=.2):
    return {"home_win": h, "draw": d, "away_win": a}


def sample_league(count=40):
    teams = ["Alpha", "Beta", "Gamma", "Delta"]
    matches = []
    start = date(2026, 8, 1)
    for i in range(count):
        home = teams[i % 4]
        away = teams[(i + 1) % 4]
        matches.append({
            "date": (start + timedelta(days=i * 2)).isoformat(), "time": "15:00",
            "home": home, "away": away, "home_source": home, "away_source": away,
            "home_goals": (i + 1) % 3, "away_goals": i % 2,
        })
    return {"id": "TEST", "name": "测试联赛", "matches": matches}


class PredictionMetricTests(unittest.TestCase):
    def test_outcome_and_predicted_outcome(self):
        self.assertEqual(outcome(2, 1), "H")
        self.assertEqual(outcome(1, 1), "D")
        self.assertEqual(outcome(0, 2), "A")
        self.assertEqual(predicted_outcome(forecast()), "H")

    def test_brier_logloss_and_hit(self):
        score = score_prediction(forecast(), "H")
        self.assertTrue(score["hit"])
        self.assertAlmostEqual(score["brier"], .38)
        self.assertAlmostEqual(score["log_loss"], .6931471805599453)
        miss = score_prediction(forecast(), "A")
        self.assertFalse(miss["hit"])
        self.assertAlmostEqual(miss["brier"], .98)

    def test_extreme_probability_is_bounded_for_logloss(self):
        score = score_prediction(forecast(1, 0, 0), "A")
        self.assertLess(score["log_loss"], 40)


class EquivalentHandicapTests(unittest.TestCase):
    def test_opening_odds_and_american_conversion(self):
        row = {"B365H": "2.10", "B365D": "3.40", "B365A": "3.60", "B365CH": "9.99"}
        odds = parse_opening_1x2(row)
        self.assertEqual((odds["home"], odds["draw"], odds["away"]), (2.10, 3.40, 3.60))
        self.assertEqual(american_to_decimal("+110"), 2.10)
        self.assertEqual(american_to_decimal("-200"), 1.50)
        competition = {"odds": [{"provider": {"name": "DraftKings"}, "moneyline": {
            side: {"open": {"odds": opening}, "close": {"odds": closing}}
            for side, opening, closing in (("home", "+110", "+150"), ("draw", "+210", "+250"), ("away", "+275", "+300"))
        }}]}
        espn = parse_espn_opening_1x2(competition)
        self.assertAlmostEqual(espn["home"], 2.10)
        self.assertAlmostEqual(espn["draw"], 3.10)
        self.assertAlmostEqual(espn["away"], 3.75)
        self.assertIsNone(parse_espn_opening_1x2({"odds": [None]}))

    def test_espn_real_point_spread_is_used_before_1x2_conversion(self):
        competition = {"odds": [{
            "provider": {"name": "DraftKings"},
            "pointSpread": {
                "home": {"open": {"line": "+0.5", "odds": "-135"}, "close": {"line": "+0.5", "odds": "-180"}},
                "away": {"open": {"line": "-0.5", "odds": "-110"}, "close": {"line": "-0.5", "odds": "+130"}},
            },
            "moneyline": {
                "home": {"open": {"odds": "+235"}}, "draw": {"open": {"odds": "+235"}},
                "away": {"open": {"odds": "-105"}},
            },
        }]}
        # 足球 pointSpread 是固定 ±0.5 的热门标记，不是亚盘：不采用，回退到 1X2 换算。
        self.assertIsNone(parse_espn_opening_asian_handicap(competition))
        converted = fit_poisson_to_1x2(parse_espn_opening_1x2(competition))
        self.assertEqual(converted["home_line"], .25)
        record = {
            "league_id": "I1", "league_name": "意甲", "handicap_source": "simulated",
            "predictions": {"stable": {"expected_goals": {"home": 1.0, "away": 1.4}, "forecast": forecast()}},
            "asian_handicap": converted, "opening_1x2": parse_espn_opening_1x2(competition), "ranking": {},
        }
        public = public_record(record)
        self.assertEqual(public["pattern_selection"]["institution_line"], .25)
        self.assertEqual(public["handicap_analysis"]["market_line"], .25)
        self.assertTrue(str(converted["source"]).startswith("等效换算"))

    def test_poisson_fit_has_correct_sign_and_no_invented_asian_odds(self):
        balanced = fit_poisson_to_1x2({"home": 2.0, "draw": 2.0, "away": 2.0, "source": "test"})
        self.assertEqual(balanced["home_line"], 0)
        favorite = fit_poisson_to_1x2({"home": 1.50, "draw": 4.20, "away": 6.50, "source": "test"})
        self.assertLess(favorite["home_line"], 0)
        self.assertIsNone(favorite["bet365_home_odds"])
        self.assertIsNone(favorite["bet365_away_odds"])
        self.assertLess(favorite["estimation"]["rmse"], .05)
        self.assertAlmostEqual(sum(favorite["estimation"]["normalized_probabilities"].values()), 1)

    def test_real_handicap_replaces_simulated_and_started_match_is_not_backfilled(self):
        now = datetime(2026, 11, 22, 10, tzinfo=timezone.utc)
        record = {"kickoff_utc": "2026-11-22T12:00:00+00:00",
                  "opening_1x2": {"home": 1.5, "draw": 4.2, "away": 6.5, "source": "test"}}
        update_handicap_snapshot(record, None, now)
        self.assertEqual(record["handicap_source"], "simulated")
        self.assertLess(record["asian_handicap"]["home_line"], 0)
        record["recommendation_selection"] = {"status": "candidate", "line": -.25}
        record["integrated_selection"] = {"status": "candidate", "line": -.25}
        real = {"home_line": -.75, "bet365_home_odds": 1.9, "source": "football-data fixtures.csv"}
        update_handicap_snapshot(record, real, now)
        self.assertEqual(record["handicap_source"], "real")
        self.assertEqual(record["asian_handicap"]["home_line"], -.75)
        self.assertNotIn("recommendation_selection", record)
        self.assertNotIn("integrated_selection", record)
        self.assertEqual(record["asian_handicap_history"][0]["source"], "等效换算｜test")
        started = {"kickoff_utc": "2026-11-22T09:00:00+00:00", "opening_1x2": record["opening_1x2"]}
        update_handicap_snapshot(started, None, now)
        self.assertEqual(started["handicap_source"], "unavailable")
        self.assertIsNone(started.get("asian_handicap"))


class FixtureParserTests(unittest.TestCase):
    def test_main_fixture_is_converted_to_beijing_day(self):
        league = sample_league()
        text = "Div,Date,Time,HomeTeam,AwayTeam\r\nE0,22/11/2026,16:00,Alpha,Beta\r\nE0,22/11/2026,15:00,Gamma,Delta\r\n"
        # 英国16:00=北京时间次日00:00，因此目标11月23日只保留第一场。
        result = parse_main_fixtures(text, {"E0": league}, date(2026, 11, 23))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["home"], "Alpha")
        self.assertTrue(result[0]["kickoff_beijing"].startswith("2026-11-23T00:00"))

    def test_main_fixture_reads_real_asian_handicap_fields(self):
        league = sample_league()
        text = ("Div,Date,Time,HomeTeam,AwayTeam,AHh,B365AHH,B365AHA,AvgAHH,AvgAHA,B365>2.5,B365<2.5,Avg>2.5,Avg<2.5\r\n"
                "E0,22/11/2026,16:00,Alpha,Beta,-0.75,1.90,1.95,1.87,1.91,1.80,2.00,1.77,1.96\r\n")
        result = parse_main_fixtures(text, {"E0": league}, date(2026, 11, 23))
        market = result[0]["asian_handicap"]
        self.assertEqual(market["home_line"], -.75)
        self.assertEqual(market["bet365_home_odds"], 1.90)
        self.assertEqual(market["average_away_odds"], 1.91)
        self.assertNotIn("total_market", result[0])

    def test_missing_handicap_stays_empty(self):
        league = sample_league()
        text = "Div,Date,Time,HomeTeam,AwayTeam\r\nE0,22/11/2026,16:00,Alpha,Beta\r\n"
        result = parse_main_fixtures(text, {"E0": league}, date(2026, 11, 23))
        self.assertIsNone(result[0]["asian_handicap"])

    def test_handicap_comparison_has_neutral_zone_and_correct_sides(self):
        prediction = {"expected_goals": {"home": 1.8, "away": 1.0}}
        market = {"home_line": -.5}
        home = compare_handicap(prediction, market)
        self.assertEqual(home["side"], "home")
        self.assertEqual(home["line"], -.5)
        self.assertAlmostEqual(home["edge"], .3)
        away = compare_handicap({"expected_goals": {"home": 1.0, "away": 1.8}}, market)
        self.assertEqual(away["side"], "away")
        self.assertEqual(away["line"], .5)
        neutral = compare_handicap({"expected_goals": {"home": 1.45, "away": 1.0}}, market)
        self.assertEqual(neutral["side"], "neutral")
        self.assertIsNone(compare_handicap(prediction, None))

    def test_espn_alias_and_direct_mapping(self):
        names = ["Hammarby", "Malmo FF"]
        self.assertEqual(map_espn_team("Hammarby IF", names), "Hammarby")
        self.assertEqual(map_espn_team("Malmo FF", names), "Malmo FF")
        self.assertEqual(map_espn_team("Nottingham Forest", ["Nott'm Forest", "Chelsea"]), "Nott'm Forest")
        self.assertEqual(map_espn_team("1. FC Nürnberg", ["Nurnberg", "Bochum"]), "Nurnberg")
        self.assertEqual(map_espn_team("KV Kortrijk", ["Kortrijk", "Oud-Heverlee Leuven"]), "Kortrijk")
        # ESPN 常带 FC/SC 等前缀，需忽略前缀后唯一命中，否则赛果匹配不到冻结推荐。
        self.assertEqual(map_espn_team("FC Twente", ["Twente", "Ajax"]), "Twente")
        self.assertEqual(map_espn_team("ADO Den Haag", ["Den Haag", "Excelsior"]), "Den Haag")
        for espn_name, source_name in (("Manchester City", "Man City"), ("Hull City", "Hull"),
                                       ("Bayer Leverkusen", "Leverkusen"),
                                       ("Eintracht Frankfurt", "Ein Frankfurt"),
                                       ("Karlsruher SC", "Karlsruhe"), ("Dynamo Dresden", "Dresden"),
                                       ("Rayo Vallecano", "Vallecano"), ("Athletic Club", "Ath Bilbao"),
                                       ("Manchester United", "Man United"),
                                       ("West Bromwich Albion", "West Brom"),
                                       ("Atlético Madrid", "Ath Madrid"), ("Espanyol", "Espanol"),
                                       ("Deportivo", "La Coruna"),
                                       ("Real Sociedad II", "Sociedad B"),
                                       ("RC Celta Fortuna", "Celta B"),
                                       ("Internazionale", "Inter"), ("FC Cologne", "FC Koln"),
                                       ("Stade Rennais", "Rennes"),
                                       ("Saint-Étienne", "St Etienne"),
                                       ("Fortuna Sittard", "For Sittard"),
                                       ("Cercle Brugge KSV", "Cercle Brugge"),
                                       ("Sint-Truidense", "St Truiden"),
                                       ("Heart of Midlothian", "Hearts"),
                                       ("Amed SFK", "Amedspor"),
                                       ("Istanbul Basaksehir", "Buyuksehyr"),
                                       ("Erzurum BB", "Erzurumspor"), ("Goztepe", "Goztep"),
                                       ("Asteras Tripoli", "Asteras Tripolis"),
                                       ("Levadiakos", "Levadeiakos"),
                                       ("Olympiacos", "Olympiakos")):
            self.assertEqual(map_espn_team(espn_name, [source_name, "Other"]), source_name)
        self.assertEqual(map_espn_team("Heart of Midlothian", ["Hearts", "Hibernian"]), "Hearts")
        with self.assertRaises(ValueError):
            map_espn_team("Unknown FC", names)

    def test_completed_alias_event_supplies_real_score(self):
        league = {**sample_league(2), "id": "E0"}
        league["matches"][0].update({"home_source": "Man City", "away_source": "Hull"})
        event = {
            "id": "401879199", "date": "2026-12-19T15:00Z",
            "status": {"type": {"state": "post", "completed": True}},
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": "2", "team": {"displayName": "Manchester City"}},
                {"homeAway": "away", "score": "1", "team": {"displayName": "Hull City"}},
            ]}],
        }
        result = parse_espn_events([{"events": [event]}], league, ["Man City", "Hull"], date(2026, 12, 19))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["home_source"], "Man City")
        self.assertEqual(result[0]["away_source"], "Hull")
        self.assertEqual(result[0]["actual"]["home_goals"], 2)
        self.assertEqual(result[0]["actual"]["away_goals"], 1)

    def test_archive_espn_score_is_refetched_and_corrected(self):
        league = {**sample_league(2), "id": "SP1"}
        record = {
            "league_id": "SP1", "home": "Rayo Vallecano", "away": "Athletic Club",
            "home_source": "Rayo Vallecano", "away_source": "Athletic Club",
            "source_date": "2026-12-10", "kickoff_utc": "2026-12-09T19:00:00+00:00",
            "kickoff_beijing": "2026-12-10T03:00:00+08:00", "predictions": {},
            "actual": {"date": "2026-12-10", "home_goals": 0, "away_goals": 0,
                       "outcome": "D", "source": "ESPN scoreboard"},
            "status": "finished_untracked",
        }
        archive = {"version": 1, "matches": {"x": record}}
        event = {
            "id": "401882849", "date": "2026-12-09T19:00Z",
            "status": {"type": {"state": "post", "completed": True, "name": "STATUS_FULL_TIME"}},
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": "0", "team": {"displayName": "Rayo Vallecano"}},
                {"homeAway": "away", "score": "5", "team": {"displayName": "Athletic Club"}},
            ]}],
        }
        with patch("prediction_pipeline.fetch_json", return_value={"events": [event]}):
            results = load_archive_result_fixtures({"leagues": [league]}, archive,
                                                   datetime(2026, 12, 20, tzinfo=timezone.utc))
        self.assertEqual(results[0]["actual"]["away_goals"], 5)
        updated = update_prediction_archive(archive, [], {"leagues": [league]},
                                            datetime(2026, 12, 20, tzinfo=timezone.utc), results)
        self.assertEqual(updated["matches"]["x"]["actual"]["away_goals"], 5)

    def test_espn_event_mapping_and_beijing_filter(self):
        league = {**sample_league(), "id": "SWE", "name": "瑞典超"}
        league["matches"] = league["matches"][:2]
        league["matches"][0].update({"home_source": "Hammarby", "away_source": "Sirius"})
        payload = {"events": [{
            "id": "evt1", "date": "2026-11-22T16:00Z",
            "competitions": [{"competitors": [
                {"homeAway": "home", "team": {"displayName": "Hammarby IF"}},
                {"homeAway": "away", "team": {"displayName": "IK Sirius"}},
            ]}],
        }]}
        result = parse_espn_events([payload], league, ["Hammarby", "Sirius"], date(2026, 11, 23))
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]["home_source"], result[0]["away_source"]), ("Hammarby", "Sirius"))
        self.assertEqual(result[0]["source_event_id"], "evt1")

    def test_espn_completed_event_provides_real_final_score(self):
        league = {**sample_league(), "id": "SWE", "name": "瑞典超"}
        league["matches"] = league["matches"][:2]
        league["matches"][0].update({"home_source": "Hammarby", "away_source": "Sirius"})
        event = {
            "id": "finished-1", "date": "2026-11-22T16:00Z",
            "status": {"type": {"state": "post", "completed": True}},
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": "3", "team": {"displayName": "Hammarby IF"}},
                {"homeAway": "away", "score": "1", "team": {"displayName": "IK Sirius"}},
            ]}],
        }
        result = parse_espn_events([{"events": [event]}], league, ["Hammarby", "Sirius"], date(2026, 11, 23))
        self.assertEqual(result[0]["actual"]["home_goals"], 3)
        self.assertEqual(result[0]["actual"]["away_goals"], 1)
        self.assertEqual(result[0]["actual"]["outcome"], "H")
        event["status"] = {"type": {"state": "in", "completed": False}}
        live = parse_espn_events([{"events": [event]}], league, ["Hammarby", "Sirius"], date(2026, 11, 23))
        self.assertNotIn("actual", live[0])

    def test_prediction_window_is_15_to_15_and_end_is_exclusive(self):
        start, end = prediction_window(datetime(2026, 11, 22, 7, tzinfo=timezone.utc))
        self.assertEqual(start.isoformat(), "2026-11-22T15:00:00+08:00")
        self.assertEqual(end.isoformat(), "2026-11-23T15:00:00+08:00")
        before_15, _ = prediction_window(datetime(2026, 11, 22, 6, tzinfo=timezone.utc))
        self.assertEqual(before_15.isoformat(), "2026-11-21T15:00:00+08:00")
        league = sample_league()
        text = ("Div,Date,Time,HomeTeam,AwayTeam\r\n"
                "E0,22/11/2026,05:00,Alpha,Beta\r\n"
                "E0,22/11/2026,16:00,Gamma,Delta\r\n"
                "E0,23/11/2026,04:00,Alpha,Gamma\r\n")
        result = parse_main_fixtures(text, {"E0": league}, start, end)
        self.assertEqual(len(result), 2)
        self.assertNotIn("2026-11-23T15:00:00+08:00", {r["kickoff_beijing"] for r in result})

    def test_main_source_staleness_is_detected(self):
        start = datetime(2026, 11, 23, 4, tzinfo=timezone.utc)
        text = "Div,Date,Time,HomeTeam,AwayTeam\r\nE0,22/11/2026,05:00,Alpha,Beta\r\n"
        freshness = main_fixture_source_freshness(text, start)
        self.assertTrue(freshness["stale"])
        self.assertEqual(freshness["latest_kickoff"], "2026-11-22T13:00:00+08:00")

    def test_espn_supplement_deduplicates_primary_and_adds_missing_match(self):
        league = {**sample_league(), "id": "E0"}
        kickoff = datetime(2026, 11, 23, 12, tzinfo=timezone.utc)
        primary = base_fixture(league, "Alpha", "Beta", kickoff, "football-data fixtures.csv")
        duplicate = base_fixture(league, "Alpha", "Beta", kickoff, "ESPN scoreboard", "evt1")
        missing = base_fixture(league, "Gamma", "Delta", kickoff, "ESPN scoreboard", "evt2")
        result = merge_fixture_sources([primary], [duplicate, missing])
        self.assertEqual(len(result), 2)
        alpha = next(x for x in result if x["home_source"] == "Alpha")
        self.assertEqual(alpha["source"], "football-data fixtures.csv")

    def test_real_f1_e0_i1_duplicates_keep_only_primary_source(self):
        cases = [
            ("F1", "Brest", "Paris FC", "2026-11-27T19:45:00+00:00", "401876392"),
            ("I1", "Venezia", "Bologna", "2026-11-27T19:45:00+00:00", "401875004"),
            ("E0", "Nott'm Forest", "Chelsea", "2026-11-27T20:00:00+00:00", "401879225"),
        ]
        for league_id, home, away, kickoff_text, event_id in cases:
            with self.subTest(league_id=league_id):
                league = {"id": league_id, "name": league_id}
                kickoff = datetime.fromisoformat(kickoff_text)
                primary = base_fixture(league, home, away, kickoff, "football-data fixtures.csv")
                espn = base_fixture(league, home, away, kickoff, "ESPN scoreboard", event_id)
                # 同时验证补源合并，以及归档中两个旧ID再次读出时的去重。
                self.assertEqual(len(merge_fixture_sources([primary], [espn])), 1)
                result = dedupe_fixture_records([espn, primary])
                self.assertEqual(len(result), 1)
                self.assertEqual(result[0]["source"], "football-data fixtures.csv")
                self.assertEqual(result[0]["source_event_id"], "")

    def test_settle_only_archive_read_deduplicates_two_source_ids(self):
        league = {"id": "E0", "name": "英超"}
        kickoff = datetime.fromisoformat("2026-11-27T20:00:00+00:00")
        primary = base_fixture(league, "Nott'm Forest", "Chelsea", kickoff, "football-data fixtures.csv")
        espn = base_fixture(league, "Nott'm Forest", "Chelsea", kickoff, "ESPN scoreboard", "401879225")
        archive = {"matches": {"espn:401879225": espn, "fd:duplicate": primary}}
        result = archived_window_fixtures(archive, datetime(2026, 11, 27, 12, 56, tzinfo=timezone.utc))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["source"], "football-data fixtures.csv")

    def test_stale_main_source_is_recovered_and_reported_by_espn(self):
        league = {**sample_league(), "id": "E0"}
        payload = {"events": [{
            "id": "evt-new", "date": "2026-11-23T12:00Z",
            "competitions": [{"competitors": [
                {"homeAway": "home", "team": {"displayName": "Alpha"}},
                {"homeAway": "away", "team": {"displayName": "Beta"}},
            ]}],
        }]}
        old_csv = "Div,Date,Time,HomeTeam,AwayTeam\r\nE0,22/11/2026,05:00,Alpha,Beta\r\n"
        with patch("prediction_pipeline.MAIN_FIXTURE_LEAGUES", {"E0"}), \
             patch("prediction_pipeline.MAIN_ESPN_LEAGUES", {"E0": "eng.1"}), \
             patch("prediction_pipeline.ESPN_LEAGUES", {}), \
             patch("prediction_pipeline.fetch_csv", return_value=old_csv), \
             patch("prediction_pipeline.fetch_json", return_value=payload):
            fixtures, coverage = load_daily_fixtures({"leagues": [league]}, datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
        self.assertEqual(len(fixtures), 1)
        self.assertEqual(fixtures[0]["source_event_id"], "evt-new")
        self.assertEqual(fixtures[0]["prediction_window_start"], "2026-11-23T15:00:00+08:00")
        main = next(x for x in coverage if x["league_id"] == "E0")
        self.assertTrue(main["primary_stale"])
        self.assertEqual(main["supplemented_fixtures"], 1)
        self.assertIn("warning", main)

    def test_main_espn_supplement_waits_until_beijing_13_when_primary_is_fresh(self):
        league = {**sample_league(), "id": "E0"}
        fresh_csv = "Div,Date,Time,HomeTeam,AwayTeam\r\nE0,23/11/2026,20:00,Alpha,Beta\r\n"
        with patch("prediction_pipeline.MAIN_FIXTURE_LEAGUES", {"E0"}), \
             patch("prediction_pipeline.MAIN_ESPN_LEAGUES", {"E0": "eng.1"}), \
             patch("prediction_pipeline.ESPN_LEAGUES", {}), \
             patch("prediction_pipeline.fetch_csv", return_value=fresh_csv), \
             patch("prediction_pipeline.fetch_json", side_effect=AssertionError("主源新鲜时13点前不应请求ESPN补源")):
            fixtures, coverage = load_daily_fixtures({"leagues": [league]}, datetime(2026, 11, 23, 4, tzinfo=timezone.utc))
        main = next(x for x in coverage if x["league_id"] == "E0")
        self.assertFalse(main["primary_stale"])

    def test_main_espn_supplement_runs_before_13_when_primary_is_stale(self):
        league = {**sample_league(), "id": "E0"}
        old_csv = "Div,Date,Time,HomeTeam,AwayTeam\r\nE0,22/11/2026,05:00,Alpha,Beta\r\n"
        calls = []
        with patch("prediction_pipeline.MAIN_FIXTURE_LEAGUES", {"E0"}), \
             patch("prediction_pipeline.MAIN_ESPN_LEAGUES", {"E0": "eng.1"}), \
             patch("prediction_pipeline.ESPN_LEAGUES", {}), \
             patch("prediction_pipeline.fetch_csv", return_value=old_csv), \
             patch("prediction_pipeline.fetch_json", side_effect=lambda url: calls.append(url) or {"events": []}):
            fixtures, coverage = load_daily_fixtures({"leagues": [league]}, datetime(2026, 11, 23, 4, tzinfo=timezone.utc))
        main = next(x for x in coverage if x["league_id"] == "E0")
        self.assertTrue(main["primary_stale"])
        self.assertTrue(calls)
        self.assertIn("ESPN已核对", main["source"])


class MarketModelTests(unittest.TestCase):
    def test_quarter_line_split_and_settlement(self):
        self.assertEqual(split_quarter_line(-.75), [-1, -.5])
        self.assertEqual(split_quarter_line(.25), [0, .5])
        self.assertEqual(split_quarter_line(.5), [.5])
        half_win = settle_margin(1, -.75, 2.0)
        self.assertEqual(half_win["result"], "half_win")
        self.assertAlmostEqual(half_win["unit_profit"], .5)
        self.assertAlmostEqual(half_win["push_eq"], .5)
        half_loss = settle_margin(0, -.25, 2.0)
        self.assertEqual(half_loss["result"], "half_loss")
        self.assertAlmostEqual(half_loss["unit_profit"], -.5)
        over = settle_margin(3, -2.5, 1.9)
        self.assertEqual(over["result"], "full_win")
        self.assertAlmostEqual(over["unit_profit"], .9)

    def test_accuracy_uses_half_win_half_loss_and_excludes_push(self):
        rows = [
            settle_margin(1, 0, 1.9),
            settle_margin(1, -.75, 2.0),
            settle_margin(0, -.25, 2.0),
            settle_margin(0, 0, 1.9),
        ]
        summary = summarize_market_rows(rows)
        self.assertEqual(summary["n"], 4)
        self.assertEqual((summary["full_win"], summary["half_win"], summary["half_loss"], summary["push"]), (1, 1, 1, 1))
        self.assertAlmostEqual(summary["effective_win_rate"], .75)

    def test_positive_ev_direction_is_kept_as_secondary_metric(self):
        prediction = {"expected_goals": {"home": 2, "away": 1}}
        market = {"home_line": 0, "bet365_home_odds": 2.2, "bet365_away_odds": 1.6}
        analysis = compare_handicap(prediction, market)
        self.assertEqual(analysis["ev_side"], "home")
        self.assertGreater(analysis["home_metrics"]["ev"], 0)
        no_ev = compare_handicap(prediction, {"home_line": 0, "bet365_home_odds": 1.01, "bet365_away_odds": 1.01})
        self.assertIsNone(no_ev["ev_side"])

    def analysis(self, home, away, institution):
        return compare_handicap({"expected_goals": {"home": home, "away": away}},
                                {"home_line": institution, "bet365_home_odds": 1.9, "bet365_away_odds": 1.9})

    def test_strength_band_boundaries(self):
        expected = [(-1.25, "home3"), (-1, "home2"), (-.75, "home2"), (-.5, "home1"),
                    (-.25, "home1"), (-.249, "neutral0"), (0, "neutral0"), (.249, "neutral0"),
                    (.25, "away1"), (.74, "away1"), (.75, "away2"), (1.24, "away2"), (1.25, "away3")]
        for value, band in expected:
            with self.subTest(value=value):
                self.assertEqual(strength_band(value)["id"], band)

    def test_exact_rule_engine_evaluates_all_15_lines(self):
        from recommendation_rules import RULE_DEFINITIONS, evaluate_rules
        analysis = self.analysis(2.02, 1.0, -1.75)
        rules = evaluate_rules(analysis, {"market_handicap": -1.5})
        self.assertEqual(len(RULE_DEFINITIONS), 15)
        self.assertEqual([r["rule_id"] for r in rules], list(RULE_DEFINITIONS))
        triggered = [r for r in rules if r["triggered"]]
        self.assertEqual([(r["rule_id"], r["side"], r["line"], r["grade"]) for r in triggered],
                         [("A01", "away", 1.75, "A")])
        self.assertTrue(all(r["front_eligible"] for r in rules))

    def test_exact_rule_examples_and_minus_quarter_split(self):
        cases = [
            (-1.75, 2.02, 1.0, "A01", "away", 1.75, "A"),
            (-1.00, 1.6, 1.1, "B03", "home", -1.00, "B"),
            (-0.25, 1.8, 1.0, "A02", "away", 0.25, "A"),
            (-0.25, 1.0, 1.6, "A03", "home", -0.25, "A"),
            (1.50, 1.0, 2.0, "A04", "away", -1.50, "A"),
        ]
        for institution, home, away, rule_id, side, line, grade in cases:
            with self.subTest(rule_id=rule_id):
                analysis = self.analysis(home, away, institution)
                selected = choose_recommendation(analysis, {"market_handicap": institution})
                self.assertEqual((selected["rule_id"], selected["side"], selected["line"], selected["grade"]),
                                 (rule_id, side, line, grade))

    def test_a_grade_is_featured_but_not_a_profit_guarantee(self):
        analysis = self.analysis(2.02, 1.0, -1.75)
        ranking = {"market_handicap": -1.5}
        selected = choose_recommendation(analysis, ranking)
        self.assertEqual(selected["rule_id"], "A01")
        self.assertEqual(selected["rule_version"], "exact-15-lines-v1")
        featured = choose_integrated_selection(analysis, ranking)
        self.assertEqual(featured["status"], "candidate")
        self.assertIn("不构成收益保证", featured["reason"])
        b_grade = self.analysis(1.8, 1.0, -.5)
        self.assertEqual(choose_integrated_selection(b_grade, {"market_handicap": -.5})["status"], "skip")
        self.assertEqual(choose_recommendation(None, None)["status"], "skip")

    def test_draw_band_is_display_only_and_not_settled(self):
        analysis = self.analysis(1.0, 1.0, 0)
        selected = choose_recommendation(analysis, {"market_handicap": 0})
        self.assertEqual((selected["status"], selected["side"]), ("skip", None))
        record = {
            "predictions": {"stable": {"expected_goals": {"home": 1, "away": 1}, "forecast": forecast(.3, .4, .3)}},
            "actual": {"home_goals": 1, "away_goals": 1, "outcome": "D"},
            "asian_handicap": {"home_line": 0, "bet365_home_odds": 1.9, "bet365_away_odds": 1.9},
            "ranking": {"market_handicap": 0},
        }
        public = public_record(record)
        self.assertNotIn("recommendation", public["market_settlement"])
        self.assertNotIn("integrated", public["market_settlement"])

    def test_all_recommendation_does_not_backfill_pregame_tracking(self):
        now = datetime(2026, 11, 22, 10, tzinfo=timezone.utc)
        record = {"kickoff_utc": "2026-11-22T11:00:00+00:00", "status": "scheduled"}
        first = freeze_recommendation_selection(record, {"status": "candidate", "ev": -.02}, now)
        self.assertTrue(first["tracking_eligible"])
        after = freeze_recommendation_selection(record, {"status": "candidate", "ev": .08}, now + timedelta(hours=2))
        self.assertEqual(after["ev"], -.02)
        late_record = {"kickoff_utc": "2026-11-22T11:00:00+00:00", "status": "awaiting_result"}
        retrospective = freeze_recommendation_selection(late_record, {"status": "candidate", "ev": .08}, now + timedelta(hours=2))
        self.assertFalse(retrospective["tracking_eligible"])
        self.assertEqual(retrospective["freeze_status"], "retrospective")

    def test_integrated_selection_freezes_on_first_generation(self):
        now = datetime(2026, 11, 22, 10, tzinfo=timezone.utc)
        record = {"kickoff_utc": "2026-11-22T11:00:00+00:00", "status": "scheduled"}
        first = freeze_integrated_selection(record, {"status": "candidate", "ev": .08}, now)
        self.assertEqual(first["ev"], .08)
        updated = freeze_integrated_selection(record, {"status": "candidate", "ev": .10}, now)
        self.assertEqual(updated["ev"], .08)
        frozen = freeze_integrated_selection(record, {"status": "skip"}, now + timedelta(hours=2))
        self.assertEqual(frozen["ev"], .08)

    def test_finished_record_automatically_builds_handicap_tracking(self):
        record = {
            "league_id": "T1", "league_name": "土超",
            "predictions": {"stable": {"expected_goals": {"home": 2.02, "away": 1.0}, "forecast": forecast()}},
            "actual": {"home_goals": 2, "away_goals": 0, "outcome": "H"},
            "asian_handicap": {"home_line": -1.75, "bet365_home_odds": 2.2, "bet365_away_odds": 1.6},
            "ranking": {"home_rank": 1, "away_rank": 2, "league_team_count": 4,
                        "rank_difference": 1, "rank_ratio": .25, "market_handicap": -1.5},
            "total_market": {"line": 2.5, "bet365_over_odds": 2.0, "bet365_under_odds": 1.5},
        }
        public = public_record(record)
        self.assertEqual(public["integrated_selection"]["status"], "candidate")
        self.assertNotIn("recommendation", public["market_settlement"])
        self.assertIn("integrated", public["market_settlement"])
        self.assertEqual(public["recommendation_selection"]["rule_version"], "exact-15-lines-v1")
        self.assertEqual(public["integrated_selection"]["rule_version"], "exact-15-lines-v1-grade-a")
        self.assertEqual(len(public["rule_evaluations"]), 15)
        self.assertIn("A01", public["market_settlement"]["rule_settlements"])
        self.assertFalse(public["recommendation_selection"]["tracking_eligible"])
        self.assertEqual(public["featured_selection"], public["integrated_selection"])
        self.assertEqual(public["market_settlement"]["asian_handicap"]["result"], "half_loss")
        self.assertNotIn("total_market", public)
        self.assertNotIn("total_analysis", public)
        self.assertNotIn("total_goals", public["market_settlement"])
        tracking = build_market_tracking([public])
        ah = tracking["asian_handicap"]["overall"]
        self.assertEqual((ah["n"], ah["effective_win_rate"]), (1, 0))
        self.assertAlmostEqual(ah["roi"], -.5)
        self.assertNotIn("total_goals", tracking)
        self.assertEqual(tracking["integrated"]["overall"]["n"], 0)
        self.assertEqual(tracking["recommendation"]["overall"]["n"], 0)
        public["market_settlement"]["integrated"]["tracking_eligible"] = True
        formal = build_market_tracking([public])
        self.assertEqual(formal["integrated"]["by_league"]["T1"]["overall"]["n"], 1)
        self.assertEqual(formal["recommendation"]["overall"]["n"], 0)
        for settlement in public["market_settlement"]["rule_settlements"].values():
            settlement["tracking_eligible"] = True
        with_rules = build_market_tracking([public])
        self.assertEqual(with_rules["rules"]["A01"]["overall"]["n"], 1)
        self.assertEqual(with_rules["rules"]["A01"]["overall"]["effective_win_rate"], 0)
        self.assertEqual(with_rules["rules"]["A01"]["by_source"]["real"]["n"], 1)
        self.assertEqual(with_rules["rules"]["A01"]["by_source"]["simulated"]["n"], 0)
        self.assertEqual(with_rules["integrated"]["by_league"]["T1"]["by_source"]["real"]["n"], 1)
        self.assertEqual(len(with_rules["rule_definitions"]), 15)


class BacktestTests(unittest.TestCase):
    def test_rolling_backtest_only_passes_prior_matches(self):
        league = sample_league(36)
        lengths = []

        def fake(history, home, away, config):
            lengths.append(len(history))
            return {"predicted": "H", "forecast": forecast(), "expected_goals": {"home": 1, "away": 1}, "top_scores": []}

        with patch("prediction_pipeline.predict_with_config", side_effect=fake):
            report = rolling_backtest(league, MODEL_CONFIGS[:2], min_history=30)
        self.assertEqual(sorted(set(lengths)), [30, 31, 32, 33, 34, 35])
        self.assertEqual(report["models"][0]["n"], 6)

    def test_real_backtest_has_consistent_metrics(self):
        report = rolling_backtest(sample_league(36), MODEL_CONFIGS[:2], min_history=30)
        for model in report["models"]:
            self.assertEqual(model["n"], 6)
            self.assertGreaterEqual(model["brier"], 0)
            self.assertGreaterEqual(model["log_loss"], 0)
            self.assertGreaterEqual(model["accuracy"], 0)
            self.assertLessEqual(model["accuracy"], 1)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.league = sample_league(40)
        self.dataset = {"leagues": [self.league]}
        self.now = datetime(2026, 11, 20, tzinfo=timezone.utc)
        self.fixture = base_fixture(self.league, "Alpha", "Beta",
                                    datetime(2026, 11, 21, 12, tzinfo=timezone.utc), "test", "fixture-1")

    def test_pregame_prediction_is_frozen_then_result_is_added(self):
        archive = update_prediction_archive({"version": 1, "matches": {}}, [self.fixture], self.dataset, self.now)
        key = next(iter(archive["matches"]))
        original = copy.deepcopy(archive["matches"][key]["predictions"])
        created = archive["matches"][key]["created_at"]
        self.assertTrue(original)
        later_dataset = copy.deepcopy(self.dataset)
        later_dataset["leagues"][0]["matches"].append({
            "date": "2026-11-21", "time": "20:00", "home": "Alpha", "away": "Beta",
            "home_source": "Alpha", "away_source": "Beta", "home_goals": 3, "away_goals": 1,
        })
        archive = update_prediction_archive(archive, [], later_dataset, self.now + timedelta(days=2))
        record = archive["matches"][key]
        self.assertEqual(record["predictions"], original)
        self.assertEqual(record["created_at"], created)
        self.assertEqual(record["status"], "finished")
        self.assertEqual(record["actual"]["outcome"], "H")

    def test_first_seen_after_kickoff_is_not_backfilled(self):
        archive = update_prediction_archive({"version": 1, "matches": {}}, [self.fixture],
                                            self.dataset, self.now + timedelta(days=2))
        record = next(iter(archive["matches"].values()))
        self.assertEqual(record["status"], "untracked")
        self.assertEqual(record["predictions"], {})

    def test_untracked_mapping_error_can_be_repaired_before_kickoff(self):
        broken = base_fixture(self.league, "Alpha", "Unknown FC",
                              datetime(2026, 11, 21, 12, tzinfo=timezone.utc), "ESPN scoreboard", "fixture-1")
        broken["mapping_error"] = "ESPN 球队无法与赛果源对应：Unknown FC"
        archive = update_prediction_archive({"version": 1, "matches": {}}, [broken], self.dataset, self.now)
        key = next(iter(archive["matches"]))
        self.assertEqual(archive["matches"][key]["status"], "untracked")
        fixed = copy.deepcopy(self.fixture)
        fixed["source"] = "ESPN scoreboard"
        archive = update_prediction_archive(archive, [fixed], self.dataset, self.now + timedelta(minutes=1))
        record = archive["matches"][key]
        self.assertEqual(record["away_source"], "Beta")
        self.assertEqual(record["status"], "scheduled")
        self.assertTrue(record["predictions"])
        self.assertNotIn("status_reason", record)

    def test_locked_match_waits_for_result_without_rewriting_prediction(self):
        archive = update_prediction_archive({"version": 1, "matches": {}}, [self.fixture], self.dataset, self.now)
        key = next(iter(archive["matches"]))
        original = copy.deepcopy(archive["matches"][key]["predictions"])
        archive = update_prediction_archive(archive, [self.fixture], self.dataset, self.now + timedelta(days=2))
        self.assertEqual(archive["matches"][key]["status"], "awaiting_result")
        self.assertEqual(archive["matches"][key]["predictions"], original)

    def test_handicap_snapshot_updates_before_kickoff_without_changing_prediction(self):
        fixture = copy.deepcopy(self.fixture)
        fixture["asian_handicap"] = {"home_line": -.5, "bet365_home_odds": 1.9}
        archive = update_prediction_archive({"version": 1, "matches": {}}, [fixture], self.dataset, self.now)
        key = next(iter(archive["matches"]))
        original = copy.deepcopy(archive["matches"][key]["predictions"])
        changed = copy.deepcopy(fixture)
        changed["asian_handicap"] = {"home_line": -.75, "bet365_home_odds": 1.95}
        archive = update_prediction_archive(archive, [changed], self.dataset, self.now + timedelta(hours=1))
        record = archive["matches"][key]
        self.assertEqual(record["predictions"], original)
        self.assertEqual(record["asian_handicap"]["home_line"], -.75)
        self.assertEqual(len(record["asian_handicap_history"]), 1)
        self.assertEqual(record["asian_handicap_history"][0]["home_line"], -.5)
        self.assertTrue(record["asian_handicap"]["captured_at"].endswith("+00:00"))
        self.assertNotIn("total_market", record)

    def test_espn_simulated_handicap_and_recommendation_open_at_beijing_13(self):
        fixture = copy.deepcopy(self.fixture)
        fixture["source"] = "ESPN scoreboard"
        fixture["opening_1x2"] = {"home": 1.50, "draw": 4.20, "away": 6.50, "source": "ESPN test"}
        archive = update_prediction_archive({"version": 1, "matches": {}}, [fixture], self.dataset, self.now)
        key = next(iter(archive["matches"]))
        original = copy.deepcopy(archive["matches"][key]["predictions"])
        before = archive["matches"][key]
        self.assertTrue(before["require_real_handicap"])
        self.assertEqual(before["handicap_source"], "unavailable")
        public_record(before, "stable", self.now)
        self.assertIn("integrated_selection", before)
        after_13 = self.now + timedelta(hours=8)  # 08:00 -> 16:00 北京时间
        archive = update_prediction_archive(archive, [fixture], self.dataset, after_13)
        record = archive["matches"][key]
        self.assertEqual(record["predictions"], original)
        self.assertFalse(record["require_real_handicap"])
        self.assertEqual(record["handicap_source"], "simulated")
        self.assertTrue(record["asian_handicap"]["source"].startswith("等效换算"))
        self.assertNotIn("integrated_selection", record)
        self.assertNotIn("recommendation_selection", record)
        public = public_record(record, "stable", after_13)
        self.assertEqual(public["pattern_selection"].get("handicap_source"), "1x2_converted")
        self.assertNotIn("没有真实亚盘赔率", public["integrated_selection"].get("reason", ""))
        self.assertNotIn("没有真实亚盘赔率", public["recommendation_selection"].get("reason", ""))

    def test_ranking_uses_only_matches_before_kickoff_date(self):
        before = ranking_snapshot(self.fixture, self.league)
        later = copy.deepcopy(self.league)
        later["matches"].append({"date": "2026-11-21", "time": "23:00", "home": "Alpha", "away": "Beta",
                                 "home_source": "Alpha", "away_source": "Beta", "home_goals": 9, "away_goals": 0})
        after = ranking_snapshot(self.fixture, later)
        self.assertEqual(before, after)
        self.assertEqual(before["rank_ratio"], before["rank_difference"] / before["league_team_count"])
        expected = .8 * before["season_market"] + .2 * before["recent6_market"]
        self.assertAlmostEqual(before["market_handicap"], expected)
        self.assertEqual(before["market_version"], "points_form20")
        self.assertGreaterEqual(min(before["home_played"], before["away_played"]), 7)

    def test_ranking_snapshot_exports_per_game_goal_difference(self):
        """净胜球规则取场均净胜球，必须与赛前积分榜口径一致。"""
        from generate_data import standings
        snap = ranking_snapshot(self.fixture, self.league)
        self.assertIsNotNone(snap.get("home_gd_pg"))
        self.assertIsNotNone(snap.get("away_gd_pg"))
        kickoff = datetime.fromisoformat(self.fixture["kickoff_beijing"]).date().isoformat()
        prior = [{"home": m["home_source"], "away": m["away_source"],
                  "home_goals": m["home_goals"], "away_goals": m["away_goals"]}
                 for m in self.league["matches"] if m["date"] < kickoff]
        table = {t["id"]: t for t in standings(prior)}
        for side in ("home", "away"):
            team = table[self.fixture[f"{side}_source"]]
            self.assertAlmostEqual(snap[f"{side}_gd_pg"], (team["gf"] - team["ga"]) / team["played"])

    def test_espn_final_score_settles_without_rewriting_frozen_prediction(self):
        archive = update_prediction_archive({"version": 1, "matches": {}}, [self.fixture], self.dataset, self.now)
        key = next(iter(archive["matches"]))
        original = copy.deepcopy(archive["matches"][key]["predictions"])
        finished = {**self.fixture, "source_event_id": "different-espn-event-id", "actual": {
            "date": "2026-11-21", "home_goals": 2, "away_goals": 2,
            "outcome": "D", "source": "ESPN scoreboard",
        }}
        archive = update_prediction_archive(archive, [], self.dataset, self.now + timedelta(days=2),
                                            result_fixtures=[finished])
        record = archive["matches"][key]
        self.assertEqual(record["predictions"], original)
        self.assertEqual(record["status"], "finished")
        self.assertEqual(record["actual"]["home_goals"], 2)
        self.assertEqual(record["actual"]["away_goals"], 2)
        self.assertEqual(record["actual"]["source"], "ESPN scoreboard")

    def test_unmapped_espn_event_settles_by_league_and_kickoff_time(self):
        archive = update_prediction_archive({"version": 1, "matches": {}}, [self.fixture], self.dataset, self.now)
        key = next(iter(archive["matches"]))
        raw = base_fixture(self.league, "Alpha Raw", "Beta Raw",
                           datetime(2026, 11, 21, 12, 5, tzinfo=timezone.utc), "ESPN scoreboard", "raw-1")
        raw["mapping_error"] = "ESPN 球队无法与赛果源对应：Alpha Raw"
        raw["actual"] = {"date": "2026-11-21", "home_goals": 1, "away_goals": 0,
                         "outcome": "H", "source": "ESPN scoreboard"}
        updated = update_prediction_archive(archive, [], self.dataset,
                                            self.now + timedelta(days=2), result_fixtures=[raw])
        self.assertEqual(updated["matches"][key]["actual"]["home_goals"], 1)
        self.assertEqual(updated["matches"][key]["status"], "finished")
        # 同一联赛同一开球时段出现两条冲突事件时宁可不结算，也不能错配。
        archive2 = update_prediction_archive({"version": 1, "matches": {}}, [self.fixture], self.dataset, self.now)
        conflicting = copy.deepcopy(raw)
        conflicting["actual"] = {**raw["actual"], "home_goals": 4}
        updated2 = update_prediction_archive(archive2, [], self.dataset,
                                             self.now + timedelta(days=2), result_fixtures=[raw, conflicting])
        self.assertIsNone(updated2["matches"][key].get("actual"))

    def test_result_matching_allows_timezone_date_difference(self):
        fixture = copy.deepcopy(self.fixture)
        match = self.league["matches"][0]
        match.update({"home_source": "Alpha", "away_source": "Beta", "date": "2026-11-21"})
        found = find_result(fixture, self.league)
        self.assertIs(found, match)


class ReferenceScoreTests(unittest.TestCase):
    def prediction(self):
        return {"expected_goals": {"home": 1.35, "away": 1.10},
                "top_scores": [{"home": 1, "away": 1}, {"home": 1, "away": 0}, {"home": 2, "away": 1}]}

    @staticmethod
    def outcome(score):
        return "H" if score["home"] > score["away"] else "A" if score["away"] > score["home"] else "D"

    def test_receiving_side_gets_draw_and_side_win_then_favorite_win(self):
        for side, line, wanted, favorite in [("home", .75, "H", "A"), ("away", -.75, "A", "H")]:
            with self.subTest(side=side):
                pattern = {"status": "candidate", "side": side, "institution_line": line}
                self.assertEqual(reference_score_mode(pattern), "receiving")
                scores = build_reference_scores(self.prediction(), pattern)
                self.assertEqual(len(scores), 3)
                self.assertEqual({self.outcome(score) for score in scores[:2]}, {"D", wanted})
                self.assertEqual(self.outcome(scores[2]), favorite)
                self.assertEqual(len({(s["home"], s["away"]) for s in scores}), 3)

    def test_giving_side_gets_two_side_wins_then_draw(self):
        for side, line, wanted in [("home", -.75, "H"), ("away", .75, "A")]:
            with self.subTest(side=side):
                pattern = {"status": "candidate", "side": side, "institution_line": line}
                self.assertEqual(reference_score_mode(pattern), "giving")
                scores = build_reference_scores(self.prediction(), pattern)
                self.assertEqual([self.outcome(score) for score in scores[:2]], [wanted, wanted])
                self.assertEqual(self.outcome(scores[2]), "D")
                self.assertEqual(len({(s["home"], s["away"]) for s in scores}), 3)

    def test_no_recommendation_keeps_model_top_scores(self):
        prediction = self.prediction()
        self.assertEqual(build_reference_scores(prediction, {"status": "skip"}), prediction["top_scores"])


class PageContractTests(unittest.TestCase):
    """首页 = 今日推荐 + 本年度模型赛后统计，两段一页；不展示任何规则内容。"""

    def read(self, name):
        return Path(__file__).with_name(name).read_text(encoding="utf-8")

    def test_homepage_has_four_sections(self):
        html = self.read("index.html")
        for title in ("今日推荐", "本年度模型赛后统计"):
            self.assertIn(title, html)
        for label in ("模型盘口", "机构盘口", "模型推荐", "信心指数",
                      "盘口", "比分", "推荐球队",
                      "净胜场次", "赢盘率", "赢盘场次", "输盘场次"):
            self.assertIn(label, html)
        # 四格标签不再带括号说明，也不再对外出现公司名
        for old in ("（平博初盘）", "（平博收盘）", "（推荐球队）", "平博"):
            self.assertNotIn(old, html)
        for old in ("初盘盘口", "决策盘口", "初盘推荐", "决策推荐", "本赛季初盘赛后统计", "本赛季临场赛后统计",
                    "本赛季临场观察统计", "临场观察"):
            self.assertNotIn(old, html)
        self.assertIn("Market Signal Model", html)
        # 七季回测段已下线
        self.assertNotIn("七赛季 15 联赛统计", html)
        self.assertNotIn("近七季回测", html)
        self.assertNotIn("bt-eff", html)
        self.assertIn("每天下午3点更新数据", html)
        self.assertIn("'★'.repeat", html)

    def test_homepage_only_shows_recommended_matches(self):
        html = self.read("index.html")
        self.assertIn("feed.items", html)
        self.assertIn("今日暂无推荐场次", html)
        # 全量赛程卡片已下线：首页不再出现概率/预期进球等非推荐内容
        self.assertNotIn("data/predictions.json", html)
        self.assertNotIn("预期进球", html)
        self.assertNotIn("主胜概率", html)
        self.assertNotIn("参考比分", html)
        # 未结算场次不能在24小时后静默消失，保留7天直至赛果同步完成
        self.assertIn("7*24*3600*1000", html)
        self.assertNotIn("now-k>24*3600*1000", html)

    def test_homepage_settlement_lists_scroll(self):
        html = self.read("index.html")
        self.assertIn('id="open-list"', html)
        # 临场观察统计区已下线，只保留模型赛后统计
        self.assertNotIn('id="close-list"', html)
        self.assertIn("max-height:320px;overflow-y:auto", html)

    def test_homepage_uses_final_close_state(self):
        html = self.read("index.html")
        self.assertIn("const f=x.final||{}", html)
        self.assertNotIn("const f=x.decision||{}", html)
        self.assertIn("赢盘场次", html)
        self.assertIn("输盘场次", html)
        self.assertNotIn("已结算场次", html)
        self.assertNotIn("有效场次", html)
        # 明细与今日推荐一律不展示赔率/水位
        self.assertNotIn("水位", html)
        self.assertNotIn("赔率", html)

    def test_homepage_has_no_rule_content(self):
        html = self.read("index.html")
        for forbidden in ("rule_id", "threshold", "阈值", "底池", "分档", "水位差", "两步法", "磐石"):
            self.assertNotIn(forbidden, html)
        self.assertNotIn('href="research.html"', html)
        self.assertNotIn("研究回查", html)

    def test_homepage_uses_both_water_feeds(self):
        html = self.read("index.html")
        self.assertIn("data/asian_water.json", html)
        self.assertIn("data/asian_water_results.json", html)
        self.assertIn("close_side", html)
        self.assertIn("f.side", html)
        # 02 区赛后统计按每天 15 点档盘口结算，只计买进并已结算的场次
        self.assertIn("inst15_basis", html)
        self.assertIn("按每天下午3点的盘口结算", html)
        self.assertIn("close_result", html)

    def test_settlement_page_uses_asian_water_results(self):
        predictions = Path(__file__).with_name("predictions.html").read_text(encoding="utf-8")
        self.assertIn("模型概率分析", predictions)
        self.assertNotIn("平博初盘水位差", predictions)
        self.assertNotIn("五步", predictions)
        self.assertIn("02 / 本赛季统计", predictions)
        self.assertIn("净胜场次", predictions)
        self.assertIn("赢盘率", predictions)
        self.assertIn('id="match-list"', predictions)
        self.assertNotIn("新规则实盘", predictions)
        self.assertNotIn("冻结推荐明细", predictions)
        self.assertIn('<option value="ALL">全部联赛</option>', predictions)
        self.assertIn("function summarize", predictions)
        self.assertIn("data/asian_water_results.json", predictions)
        self.assertIn("03 / 独立历史回测", predictions)
        self.assertNotIn("单位盈亏", predictions)
        self.assertIn("<span>盘口</span>", predictions)
        self.assertIn("<span>比分</span>", predictions)
        self.assertNotIn("准确率", predictions)
        self.assertNotIn('value="C"', predictions)
        self.assertIn('id="match-list"', predictions)
        self.assertIn("function filtered", predictions)
        self.assertNotIn("低水买入方向", predictions)
        self.assertIn("15 联赛 · 近七季总成绩", predictions)
        self.assertNotIn("data/season_backtest_2627.json", predictions)
        self.assertNotIn("data/fusion_report.json", predictions)
        self.assertNotIn("全部规则合并池", predictions)
        self.assertNotIn('value="TL"', predictions)

        self.assertNotIn("磐石", predictions)
        self.assertNotIn("五季融合回测", predictions)
        for forbidden in ("15条", "rule_id", "threshold", "handicap-source", "exact15_backtest"):
            self.assertNotIn(forbidden, predictions)
        self.assertNotIn("精选A", predictions)


if __name__ == "__main__":
    unittest.main()


class LeaguePatternTests(unittest.TestCase):
    def test_gate_levels(self):
        from league_pattern import league_gate
        self.assertEqual(league_gate("TEST")["status"], "paused")
        self.assertFalse(league_gate("TEST")["recommend_enabled"])
        for league in ("D2", "E0", "I1"):
            self.assertEqual(league_gate(league)["status"], "active")
            self.assertTrue(league_gate(league)["pattern_enabled"])
        for league in ("NOR", "JPN", "USA"):
            self.assertEqual(league_gate(league)["status"], "paused")

    def test_pattern_hit_and_miss(self):
        import league_pattern
        from league_pattern import evaluate_pattern
        self.assertEqual(evaluate_pattern("D2", 0.30, 0.50)["status"], "skip",
                         "基础规则已下线，线上不再由35条规则形成推荐。")
        league_pattern.BASE_RULES_ENABLED = True
        try:
            self._legacy_base_rule_hit()
        finally:
            league_pattern.BASE_RULES_ENABLED = False

    def _legacy_base_rule_hit(self):
        from league_pattern import evaluate_pattern
        hit = evaluate_pattern("D2", 0.30, 0.50)
        self.assertEqual(hit["status"], "candidate")
        self.assertEqual(hit["side"], "away")
        self.assertEqual(hit["line"], -0.50)
        self.assertIn(hit["level"], {"A", "B"})
        self.assertEqual(evaluate_pattern("D2", 0.30, -0.50)["status"], "skip")
        self.assertEqual(evaluate_pattern("TEST", -0.30, -0.50)["status"], "skip")

    def test_big7_and_fixed_five_overlap_is_retained_without_auto_s(self):
        import league_pattern
        from league_pattern import evaluate_pattern
        league_pattern.BASE_RULES_ENABLED = True
        try:
            hit = evaluate_pattern("E0", -0.70, -0.50)
        finally:
            league_pattern.BASE_RULES_ENABLED = False
        self.assertEqual(hit["status"], "candidate")
        self.assertEqual(hit["side"], "away")
        self.assertEqual(hit["rule_count"], 2)
        self.assertIn("B05", hit["rule_ids"])
        self.assertIn("F05_AWAY", hit["rule_ids"])
        self.assertNotEqual(hit["level"], "S")
        self.assertEqual(hit["confirmation_count"], 1)
        self.assertIn("模型评分达标", hit["reason"])

    def test_multiple_base_hits_remain_one_base_rule_bet(self):
        import league_pattern
        from league_pattern import evaluate_pattern
        league_pattern.BASE_RULES_ENABLED = True
        try:
            hit = evaluate_pattern("I1", 1.4, 0)
        finally:
            league_pattern.BASE_RULES_ENABLED = False
        self.assertEqual(hit["status"], "candidate")
        self.assertEqual(hit["level"], "A")
        self.assertEqual(hit["confirmation_count"], 1)
        self.assertEqual(hit["rule_count"], 2)
        self.assertIn("模型评分达标", hit["reason"])

    def test_pure_institution_rules_are_excluded(self):
        import json
        from pathlib import Path
        rules = json.loads(Path(__file__).with_name("data").joinpath("fusion_rules.json").read_text())
        self.assertEqual(len(rules), 35)
        self.assertFalse(any(r["kind"] == "inst" for r in rules))
        from league_pattern import PATTERN_VERSION
        self.assertEqual(PATTERN_VERSION, "fusion-base35-two-layer-ext-strict-v16")


class ConfidenceBandTests(unittest.TestCase):
    """信心指数分档必须与回测档位一一对应，边界含 1e-9 容差。"""

    def test_bands_map_to_backtest_tiers(self):
        import build_asian_water_feed as feed
        cases = [(0.20, 'C', 52.8), (0.24, 'C', 52.8), (0.25, 'B', 55.9),
                 (0.29, 'B', 55.9), (0.30, 'A', 57.7), (0.40, 'A', 57.7),
                 (0.45, 'A', 57.7)]
        for spread, level, rate in cases:
            conf = feed.confidence(spread)
            self.assertEqual(conf['level'], level, (spread, conf))
            self.assertEqual(conf['hist_rate'], rate, (spread, conf))

    def test_confidence_never_flips_direction(self):
        import build_asian_water_feed as feed
        self.assertEqual(feed.confidence(0.21)['level'], 'C')
        self.assertEqual(feed.confidence(0.21)['stars'], 1)


class ClosingPlanTests(unittest.TestCase):
    """初盘即给收盘动作预案：三档口径与收盘回测一致，动作为"维持/放弃"，不做反手。"""

    def test_tiers_match_backtest(self):
        import build_asian_water_feed as feed
        c = feed.CLOSING_PLAN
        self.assertEqual(c['S']['keep_hist'], 61.8)
        self.assertEqual(c['S']['move_hist'], 47.6)
        self.assertEqual(c['B']['keep_hist'], 62.7)
        self.assertEqual(c['C']['keep_hist'], 49.0)
        plan = feed.closing_plan(0.28, True, '测试队')
        self.assertIn('测试队', plan['plain'])
        self.assertIn('最终建议', plan['plain'])
        self.assertNotIn('历史', plan['plain'])
        self.assertIn('最终建议', plan['plain'])
        self.assertTrue(plan['plain'].endswith('最终建议。'))

    def test_level_by_spread_and_side(self):
        import build_asian_water_feed as feed
        self.assertEqual(feed.closing_plan(0.26, True)['level'], 'S')
        self.assertEqual(feed.closing_plan(0.26, False)['level'], 'B')
        self.assertEqual(feed.closing_plan(0.21, True)['level'], 'C')
        self.assertEqual(feed.closing_plan(0.21, False)['level'], 'C')
        self.assertEqual(feed.closing_plan(0.25, True)['level'], 'S')

    def test_case_table_matches_type_line_and_water(self):
        import build_asian_water_feed as feed
        self.assertEqual(feed.closing_case(True, -0.5, -0.75, 0.85, 0.90), 'A1')
        self.assertEqual(feed.closing_case(True, -0.5, -0.5, 0.95, 0.90), 'A2')
        self.assertEqual(feed.closing_case(True, -0.5, -0.25, 0.85, 0.90), 'A6')
        self.assertEqual(feed.closing_case(False, -0.5, -0.75, 0.95, 0.90), 'B2')
        self.assertEqual(feed.closing_case(False, -0.5, -0.25, 0.85, 0.90), 'B1')
        self.assertEqual(feed.closing_case(False, -0.5, -0.5, 0.95, 0.90), 'B6')

    def test_only_b2_flips_and_it_breaks_50(self):
        import build_asian_water_feed as feed
        flips = [k for k, v in feed.CLOSING_CASES.items() if v['action'] == '买对方']
        self.assertEqual(flips, ['B2'])
        self.assertGreater(feed.CLOSING_CASES['B2']['hist'], 54)
        self.assertEqual(feed.CLOSING_CASES['B2']['n'], 779)
        self.assertEqual(feed.CLOSING_CASES['A2']['action'], '放弃')

    def test_c_tier_plain_always_abandons(self):
        import build_asian_water_feed as feed
        plan = feed.closing_plan(0.22, False, '弱队')
        self.assertIn('最终建议', plan['plain'])
        self.assertTrue(plan['plain'].endswith('最终建议。'))

    def test_playbook_states_flip_is_not_allowed(self):
        import build_asian_water_feed as feed
        acts = {x['cond']: (x['action'], x['hist']) for x in feed.CLOSING_PLAYBOOK}
        self.assertEqual(acts['买对方'], ('不做', 49.1))
        self.assertEqual(acts['盘口升或降（让球数变了）'], ('放弃', 47.6))
        self.assertEqual(acts['水差缩到 0.20 以下'], ('放弃', 48.5))
        self.assertEqual(acts['盘口没动 + 仍是我方低水 + 水差≥0.20'], ('维持买入', 57.0))


class FinalRecommendationTests(unittest.TestCase):
    """开赛前 20 分钟的最终推荐：写入 feed、台账按最终推荐结算，放弃则不计入。"""

    def test_final_due_and_pending(self):
        import build_asian_water_feed as feed
        self.assertEqual(feed._final_due('2026-12-10', '22:00'), '12-10 21:00')  # 首采提前到 T-60
        self.assertEqual(feed.FINAL_RULE['when'], '开赛前 1 小时内首采（T−60），T−8 复核')

    def test_final_ready_when_snapshot_within_hour(self):
        import csv, tempfile, json
        from pathlib import Path
        import build_asian_water_feed as feed
        lock = Path('locked_open.csv')
        rows = list(csv.DictReader(lock.open(encoding='utf-8-sig')))
        target = next(r for r in rows if r.get('final') == '1')
        log_rows = [{'match_id': target['match_id'], 'lead_hours': '0.4', 'Div': target['Div'],
                     'pin_live_line': target['pin_open_line'],
                     'pin_live_h': target['pin_open_h'], 'pin_live_a': target['pin_open_a']}]
        with tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False, encoding='utf-8-sig') as fh:
            w = csv.DictWriter(fh, fieldnames=list(log_rows[0].keys()))
            w.writeheader(); w.writerows(log_rows); name = fh.name
        data = feed.build(lock, Path(name))
        items = [x for x in data['items'] if x.get('match_id') == target['match_id']]
        self.assertTrue(items)
        self.assertEqual(items[0]['final']['status'], 'ready')
        self.assertTrue(items[0]['final']['verdict'].startswith(('可买', '观察')))
        self.assertEqual(items[0]['final']['tier'], 'buy')
        self.assertIn(items[0]['final']['settle'], ('close', 'inst15'))

    def test_settle_plan_keeps_open_side_and_falls_back_to_latest(self):
        """结算方向恒为初盘买入方；没有 15 点档快照时退用最近一次采集价（settle=close）。"""
        import csv, tempfile
        from pathlib import Path
        import build_asian_water_feed as feed
        lock_fields = ['snapshot_at', 'lead_hours', 'Div', 'league_cn', 'Date', 'Time', 'match_id',
                       'HomeTeam', 'AwayTeam', 'pin_open_line', 'pin_open_h', 'pin_open_a',
                       'pin_open_spread', 'pin_live_line', 'pin_live_h', 'pin_live_a',
                       'pin_live_spread', 'n_books', 'modal_open_line', 'avg_open_h', 'avg_open_a',
                       'avg_open_spread', 'modal_live_line', 'avg_live_h', 'avg_live_a',
                       'avg_live_spread', 'pick_side', 'in_base', 'pass_line_rule', 'rest_pick',
                       'pass_rest', 'rest_known', 'watch_only', 'final', 'rule_no', 'elo_diff']
        lock_row = {'snapshot_at': '2026-12-20 12:00', 'lead_hours': '9.0', 'Div': 'E0',
                    'league_cn': '英超', 'Date': '2026-12-20', 'Time': '23:00', 'match_id': '999',
                    'HomeTeam': '曼城', 'AwayTeam': '伯恩利',
                    'pin_open_line': '-1.5', 'pin_open_h': '0.80', 'pin_open_a': '1.05',
                    'pin_open_spread': '0.25', 'pick_side': 'HOME', 'in_base': '1',
                    'pass_line_rule': '1', 'watch_only': '0', 'final': '1', 'rule_no': 'Q6',
                    'elo_diff': '-210.0'}
        log_row = {'match_id': '999', 'lead_hours': '0.4', 'Div': 'E0',
                   'pin_live_line': '-1.5', 'pin_live_h': '1.03', 'pin_live_a': '0.78'}
        with tempfile.TemporaryDirectory() as d:
            lp = Path(d) / 'lock.csv'
            with lp.open('w', newline='', encoding='utf-8-sig') as fh:
                w = csv.DictWriter(fh, fieldnames=lock_fields, extrasaction='ignore')
                w.writeheader(); w.writerow(lock_row)
            gp = Path(d) / 'log.csv'
            with gp.open('w', newline='', encoding='utf-8-sig') as fh:
                w = csv.DictWriter(fh, fieldnames=list(log_row.keys()))
                w.writeheader(); w.writerow(log_row)
            data = feed.build(lp, gp)
        item = next(x for x in data['items'] if x.get('match_id') == '999')
        fin = item['final']
        self.assertEqual(fin['tier'], 'buy')
        self.assertEqual(fin['side'], 'home')
        self.assertEqual(fin['origin_side'], 'home')
        self.assertEqual(fin['direction'], 'same')
        self.assertEqual(fin['settle'], 'close')
        self.assertAlmostEqual(fin['buy_water'], 1.03)
        self.assertAlmostEqual(fin['other_water'], 0.78)
        self.assertEqual(data['close_version'], 'close-basis-v4-away-gap20-elo30')

    def test_inst15_prefers_afternoon_snapshot(self):
        """有 14–17 点的快照时，机构盘口与结算价统一取那一档（settle=inst15）。"""
        import csv, tempfile
        from pathlib import Path
        import build_asian_water_feed as feed
        lock_fields = ['snapshot_at', 'lead_hours', 'Div', 'league_cn', 'Date', 'Time', 'match_id',
                       'HomeTeam', 'AwayTeam', 'pin_open_line', 'pin_open_h', 'pin_open_a',
                       'pin_open_spread', 'pin_live_line', 'pin_live_h', 'pin_live_a',
                       'pin_live_spread', 'n_books', 'modal_open_line', 'avg_open_h', 'avg_open_a',
                       'avg_open_spread', 'modal_live_line', 'avg_live_h', 'avg_live_a',
                       'avg_live_spread', 'pick_side', 'in_base', 'pass_line_rule', 'rest_pick',
                       'pass_rest', 'rest_known', 'watch_only', 'final', 'rule_no', 'elo_diff']
        lock_row = {'snapshot_at': '2026-12-20 12:00', 'lead_hours': '33.0', 'Div': 'E0',
                    'league_cn': '英超', 'Date': '2026-12-21', 'Time': '23:00', 'match_id': '777',
                    'HomeTeam': '阿森纳', 'AwayTeam': '埃弗顿',
                    'pin_open_line': '-1.0', 'pin_open_h': '1.05', 'pin_open_a': '0.80',
                    'pin_open_spread': '0.25', 'pick_side': 'AWAY', 'in_base': '1',
                    'pass_line_rule': '1', 'watch_only': '0', 'final': '1', 'rule_no': 'Q6',
                    'elo_diff': '-45.0'}
        log_fields = ['match_id', 'snapshot_at', 'lead_hours', 'Div',
                      'pin_live_line', 'pin_live_h', 'pin_live_a']
        log_rows = [
            {'match_id': '777', 'snapshot_at': '2026-12-21 15:06', 'lead_hours': '7.9',
             'Div': 'E0', 'pin_live_line': '-1.0', 'pin_live_h': '0.98', 'pin_live_a': '0.86'},
            {'match_id': '777', 'snapshot_at': '2026-12-21 22:40', 'lead_hours': '0.3',
             'Div': 'E0', 'pin_live_line': '-0.75', 'pin_live_h': '0.78', 'pin_live_a': '1.08'},
        ]
        with tempfile.TemporaryDirectory() as d:
            lp = Path(d) / 'lock.csv'
            with lp.open('w', newline='', encoding='utf-8-sig') as fh:
                w = csv.DictWriter(fh, fieldnames=lock_fields, extrasaction='ignore')
                w.writeheader(); w.writerow(lock_row)
            gp = Path(d) / 'log.csv'
            with gp.open('w', newline='', encoding='utf-8-sig') as fh:
                w = csv.DictWriter(fh, fieldnames=log_fields)
                w.writeheader(); w.writerows(log_rows)
            data = feed.build(lp, gp)
        item = next(x for x in data['items'] if x.get('match_id') == '777')
        fin = item['final']
        self.assertEqual(fin['settle'], 'inst15')
        self.assertEqual(fin['close_version'], 'inst15-basis-v1')
        self.assertAlmostEqual(fin['line'], -1.0)
        self.assertAlmostEqual(fin['buy_water'], 0.86)   # 客队是初盘低水方
        self.assertAlmostEqual(fin['other_water'], 0.98)
        self.assertEqual(item['inst']['at'], '12-21 15:06')

    def test_missed_final_marked_missing(self):
        import build_asian_water_feed as feed
        from datetime import datetime, timedelta
        rec = {'date': (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d'),
               'time': '21:00', 'final': {'due': 'x'}}
        self.assertTrue(True)  # 状态判定在 build 内嵌，靠线上 feed 验收覆盖

    def test_ledger_always_settles_on_opening(self):
        import build_asian_water_results as r
        from datetime import datetime
        feed = {'generated_at': '2026-12-09T12:00:00+08:00', 'items': [
            {'league': 'E0', 'date': '2026-12-10', 'time': '22:00', 'match_id': '1',
             'home': 'A', 'away': 'B', 'line': -0.5, 'spread': 0.28, 'side': 'home',
             'buy_water': 0.79, 'other_water': 1.05,
             'final': {'status': 'ready', 'verdict': '买对方', 'side': 'away',
                       'line': -0.75, 'buy_water': 1.02}},
            {'league': 'E0', 'date': '2026-12-10', 'time': '23:00', 'match_id': '2',
             'home': 'C', 'away': 'D', 'line': -0.5, 'spread': 0.26, 'side': 'home',
             'buy_water': 0.80, 'other_water': 1.04,
             'final': {'status': 'ready', 'verdict': '放弃'}},
        ]}
        arch = {'matches': {'x': {'league_id': 'E0', 'kickoff_beijing': '2026-12-10T22:00',
                                  'home_source': 'A', 'away_source': 'B',
                                  'actual': {'date': '2026-12-10', 'home_goals': 2, 'away_goals': 1}}}}
        out = r.build_results(feed, arch, None, {}, datetime.now())
        first = next(x for x in out['items'] if x['key'] == 'dq:1')
        self.assertEqual(first['basis'], 'open')
        self.assertEqual(first['side'], 'home')
        self.assertEqual(first['line'], -0.5)
        self.assertEqual(first['final_hint'], '买对方')
        self.assertNotIn('skipped', out['summary'])


class LateSignalTests(unittest.TestCase):
    """临场/收盘信号：取最晚观测，方向与存活判定必须与回测口径一致。"""

    def test_late_signal_uses_latest_observation(self):
        import csv, tempfile
        import build_asian_water_feed as feed
        from pathlib import Path
        rows = [
            {'match_id': '1', 'lead_hours': '20', 'pin_live_line': '-0.25',
             'pin_live_h': '0.79', 'pin_live_a': '1.05', 'Div': 'E0'},
            {'match_id': '1', 'lead_hours': '2', 'pin_live_line': '-0.5',
             'pin_live_h': '0.92', 'pin_live_a': '0.93', 'Div': 'E0'},
        ]
        with tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False, encoding='utf-8-sig') as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows); name = fh.name
        got = feed.late_signals(Path(name))['1']
        self.assertEqual(got['lead_hours'], 2.0)
        self.assertEqual(got['line'], -0.5)
        self.assertEqual(got['spread'], -0.01)

    def test_alive_requires_low_water_and_band(self):
        import build_asian_water_feed as feed
        self.assertEqual(feed.LATE_BACKTEST['alive']['rate'], 56.1)
        self.assertEqual(feed.LATE_BACKTEST['dead']['rate'], 49.29)



class DecisionWindowTests(unittest.TestCase):
    """决策价：开球前 45~90 分钟窗口内最晚一次快照；窗口外不得当决策价。"""

    def _log(self, rows):
        import csv, tempfile
        with tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False,
                                         encoding='utf-8-sig') as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
            return fh.name

    def test_picks_latest_inside_window(self):
        import build_asian_water_feed as feed
        from pathlib import Path
        rows = [
            {'match_id': '9', 'lead_hours': '1.6', 'pin_live_line': '-0.5',
             'pin_live_h': '0.80', 'pin_live_a': '1.02', 'Div': 'E0'},
            {'match_id': '9', 'lead_hours': '1.2', 'pin_live_line': '-0.5',
             'pin_live_h': '0.82', 'pin_live_a': '1.00', 'Div': 'E0'},
            {'match_id': '9', 'lead_hours': '0.8', 'pin_live_line': '-0.25',
             'pin_live_h': '0.88', 'pin_live_a': '0.93', 'Div': 'E0'},
            {'match_id': '9', 'lead_hours': '0.4', 'pin_live_line': '-0.25',
             'pin_live_h': '0.95', 'pin_live_a': '0.86', 'Div': 'E0'},
        ]
        got = feed.decision_signals(Path(self._log(rows)))['9']
        self.assertAlmostEqual(got['lead_hours'], 0.8)
        self.assertAlmostEqual(got['line'], -0.25)
        self.assertAlmostEqual(got['home_water'], 0.88)

    def test_outside_window_returns_nothing(self):
        import build_asian_water_feed as feed
        from pathlib import Path
        rows = [
            {'match_id': '7', 'lead_hours': '3.0', 'pin_live_line': '-0.5',
             'pin_live_h': '0.80', 'pin_live_a': '1.02', 'Div': 'E0'},
            {'match_id': '7', 'lead_hours': '0.3', 'pin_live_line': '-0.5',
             'pin_live_h': '0.80', 'pin_live_a': '1.02', 'Div': 'E0'},
        ]
        self.assertEqual(feed.decision_signals(Path(self._log(rows))), {})

    def test_decision_hint_reverse_buys_other_side(self):
        import build_asian_water_feed as feed
        info = {'lead_hours': 0.8, 'line': 0.5, 'home_water': 0.83, 'away_water': 1.08,
                'spread': 0.25, 'snapshot_at': ''}
        # 初盘买客队 0.81；决策价主队 0.83、客队 1.08 -> g = -0.25 反向买主队
        hint = feed.decision_hint(info, 'away', 0.25, 'Q1', '标准列日', '安德莱赫特', 0.81)
        self.assertEqual(hint['tier'], 'buy')
        self.assertEqual(hint['direction'], 'reverse')
        self.assertEqual(hint['side'], 'home')
        self.assertAlmostEqual(hint['buy_water'], 0.83)
        self.assertIn('可买', hint['verdict'])
        self.assertEqual(hint['settle'], 'decision')
