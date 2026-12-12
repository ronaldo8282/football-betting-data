"""Per-match Polymarket spread selection.

These tests build market dicts in memory. They do not call Polymarket or Google.
"""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fetch_polymarket_spreads as pm


EXPECTED_COLUMNS = (
    "抓取時間(HKT)",
    "開賽時間(HKT)",
    "聯賽",
    "對賽組合 (主 vs 客)",
    "盤口類型",
    "讓球線",
    "Polymarket 報價 (¢)",
    "買入價",
    "賣出價",
    "成交量",
    "流動性",
    "流動性排名(1/2)",
    "換算歐洲賠率",
    "Polymarket 報價頁",
)


def make_market(
    *,
    liquidity=5000,
    volume=None,
    price="0.25",
    bid=0.24,
    ask=0.26,
    label="Home FC (-1.5)",
    line=-1.5,
    market_type="spreads",
    closed=False,
    active=True,
    accepting=True,
    include_liquidity=True,
    liquidity_key="liquidityNum",
):
    market = {
        "sportsMarketType": market_type,
        "outcomePrices": json.dumps([str(price), "0.75"]),
        "outcomes": json.dumps(["Home FC", "Away FC"]),
        "bestBid": bid,
        "bestAsk": ask,
        "groupItemTitle": label,
        "line": line,
        "closed": closed,
        "active": active,
        "acceptingOrders": accepting,
    }
    if include_liquidity and liquidity is not None:
        market[liquidity_key] = liquidity
    if volume is not None:
        market["volumeNum"] = volume
    return market


class SelectionTests(unittest.TestCase):
    def test_threshold_is_fifty_percent(self):
        self.assertEqual(pm.SECOND_BEST_LIQUIDITY_RATIO, Decimal("0.50"))
        self.assertEqual(pm.MAX_LINES_PER_MATCH, 2)

    def test_keeps_second_line_when_it_is_at_least_half_the_best(self):
        markets = [
            make_market(liquidity=1000, label="Away FC (-1.5)", line=-1.5),
            make_market(liquidity=500, label="Home FC (-1.5)", line=-1.5),
            make_market(liquidity=499, label="Away FC (-2.5)", line=-2.5),
        ]
        chosen = pm.select_match_lines(markets)
        self.assertEqual([item["label"] for item in chosen], ["Away FC (-1.5)", "Home FC (-1.5)"])
        self.assertEqual([item["liquidity_rank"] for item in chosen], ["1", "2"])

    def test_drops_second_line_below_half(self):
        markets = [
            make_market(liquidity=1000, label="Away FC (-1.5)"),
            make_market(liquidity=499, label="Home FC (-1.5)"),
        ]
        chosen = pm.select_match_lines(markets)
        self.assertEqual(len(chosen), 1)
        self.assertEqual(chosen[0]["label"], "Away FC (-1.5)")
        self.assertEqual(chosen[0]["liquidity_rank"], "1")

    def test_never_keeps_a_third_line_even_when_it_ties(self):
        markets = [
            make_market(liquidity=5000, label="C FC (-3.5)"),
            make_market(liquidity=5000, label="A FC (-1.5)"),
            make_market(liquidity=5000, label="B FC (-2.5)"),
        ]
        chosen = pm.select_match_lines(markets)
        self.assertEqual([item["label"] for item in chosen], ["A FC (-1.5)", "B FC (-2.5)"])
        self.assertEqual([item["liquidity_rank"] for item in chosen], ["1", "2"])

    def test_placeholder_without_a_bid_is_not_selected_even_with_huge_liquidity(self):
        markets = [
            make_market(
                liquidity=500000,
                price="0.47",
                bid=None,
                ask=0.94,
                label="Home FC (-4.5)",
            ),
            make_market(liquidity=1000, price="0.205", bid=0.20, ask=0.21, label="Away FC (-1.5)"),
        ]
        self.assertEqual(pm.classify_market(markets[0]), "placeholder")
        self.assertTrue(pm.is_placeholder_quote(Decimal("0.47"), None))
        self.assertTrue(pm.is_placeholder_quote(Decimal("0.465"), Decimal("0")))
        chosen = pm.select_match_lines(markets)
        self.assertEqual([item["label"] for item in chosen], ["Away FC (-1.5)"])

    def test_match_with_only_placeholders_stores_nothing(self):
        markets = [
            make_market(liquidity=7.24, price="0.47", bid=None, ask=0.94, label="Home FC (-4.5)"),
            make_market(liquidity=8.19, price="0.465", bid=None, ask=0.93, label="Away FC (-4.5)"),
            make_market(liquidity=30, price="0.36", bid=None, ask=0.72, label="Home FC (-5.5)"),
        ]
        self.assertEqual(pm.select_match_lines(markets), [])

    def test_real_46_cent_quote_with_a_bid_is_kept(self):
        market = make_market(
            liquidity=12984.23,
            price="0.46",
            bid=0.45,
            ask=0.47,
            label="Paris Saint-Germain FC (-1.5)",
        )
        self.assertFalse(pm.is_placeholder_quote(Decimal("0.46"), Decimal("0.45")))
        self.assertEqual(pm.classify_market(market), "keep")
        chosen = pm.select_match_lines([market])
        self.assertEqual(len(chosen), 1)
        self.assertEqual(chosen[0]["label"], "Paris Saint-Germain FC (-1.5)")

    def test_thin_book_is_not_real_liquidity(self):
        thin = make_market(liquidity=199, price="0.21", bid=0.20, ask=0.22, label="Home FC (-3.5)")
        enough = make_market(liquidity=200, price="0.21", bid=0.20, ask=0.22, label="Away FC (-1.5)")
        self.assertEqual(pm.classify_market(thin), "thin_liquidity")
        self.assertEqual(pm.classify_market(enough), "keep")
        self.assertEqual(pm.select_match_lines([thin]), [])

    def test_no_bid_outside_the_placeholder_band_is_excluded(self):
        market = make_market(liquidity=3230, price="0.007", bid=None, ask=0.014, label="Home FC (-3.5)")
        self.assertEqual(pm.classify_market(market), "no_bid")
        self.assertEqual(pm.select_match_lines([market]), [])

    def test_ignores_totals_and_first_half_spreads(self):
        markets = [
            make_market(liquidity=9000, market_type="totals", label="O/U 2.5"),
            make_market(liquidity=8000, market_type="first_half_spreads", label="Away FC 1st Half (-1.5)"),
            make_market(liquidity=1000, label="Away FC (-1.5)"),
        ]
        chosen = pm.select_match_lines(markets)
        self.assertEqual([item["label"] for item in chosen], ["Away FC (-1.5)"])

    def test_volume_fallback_when_liquidity_is_missing_or_not_positive(self):
        missing = make_market(
            include_liquidity=False,
            volume=5000,
            label="Away FC (-1.5)",
        )
        zero = make_market(liquidity=0, volume=4000, label="Home FC (-1.5)")
        zero["liquidity"] = "0"
        present = make_market(liquidity=8000, volume=50, label="Away FC (-2.5)")
        self.assertEqual(pm.liquidity_figure(missing), (Decimal("5000"), "volumeNum"))
        self.assertEqual(pm.liquidity_figure(zero), (Decimal("4000"), "volumeNum"))
        self.assertEqual(pm.liquidity_figure(present)[1], "liquidityNum")
        chosen = pm.select_match_lines([missing, zero])
        self.assertEqual(chosen[0]["liquidity_source"], "volumeNum")
        self.assertEqual(chosen[0]["label"], "Away FC (-1.5)")
        # 4000 is 80% of 5000, so both lines stay.
        self.assertEqual(len(chosen), 2)

    def test_string_liquidity_is_the_primary_figure_when_liquidity_num_is_absent(self):
        market = make_market(include_liquidity=False, label="Home FC (-1.5)")
        market["liquidity"] = "10302.9825"
        value, source = pm.liquidity_figure(market)
        self.assertEqual(source, "liquidity")
        self.assertEqual(value, Decimal("10302.9825"))


class RowFormatTests(unittest.TestCase):
    def test_columns_match_the_snapshot_header(self):
        self.assertEqual(pm.SHEET_COLUMNS, EXPECTED_COLUMNS)

    def test_quote_page_odds_and_hkt_kickoff(self):
        event = {
            "slug": "epl-ful-bre-2026-12-12",
            "startTime": "2026-12-12T15:00:00Z",
            "_league": "English Premier League",
            "teams": [
                {"ordering": "home", "name": "Fulham FC"},
                {"ordering": "away", "name": "Brentford FC"},
            ],
        }
        chosen = pm.select_match_lines(
            [
                make_market(
                    liquidity=10302.9825,
                    volume=21.888889,
                    price="0.205",
                    bid=0.2,
                    ask=0.21,
                    label="Brentford FC (-1.5)",
                )
            ]
        )
        self.assertEqual(len(chosen), 1)
        row = pm.build_sheet_row(event, chosen[0], "2026-12-10 22:00:00+08:00")
        self.assertEqual(tuple(row.keys()), pm.SHEET_COLUMNS)
        self.assertEqual(row["Polymarket 報價 (¢)"], "20.50")
        self.assertEqual(row["買入價"], "20.00")
        self.assertEqual(row["賣出價"], "21.00")
        self.assertEqual(row["換算歐洲賠率"], "4.88")
        self.assertEqual(row["成交量"], "21.89")
        self.assertEqual(row["流動性"], "10302.98")
        self.assertEqual(row["流動性排名(1/2)"], "1")
        self.assertEqual(row["盤口類型"], "讓球")
        self.assertEqual(row["讓球線"], "Brentford FC (-1.5)")
        self.assertEqual(row["對賽組合 (主 vs 客)"], "Fulham FC vs Brentford FC")
        self.assertEqual(row["聯賽"], "English Premier League")
        self.assertEqual(row["開賽時間(HKT)"], "2026-12-12 23:00:00+08:00")
        self.assertEqual(
            row["Polymarket 報價頁"],
            "https://polymarket.com/event/epl-ful-bre-2026-12-12-more-markets",
        )

    def test_more_markets_slug_is_not_doubled(self):
        self.assertEqual(
            pm.more_markets_url("epl-ful-bre-2026-12-12-more-markets"),
            "https://polymarket.com/event/epl-ful-bre-2026-12-12-more-markets",
        )

    def test_hkt_conversion_rolls_the_date_and_keeps_same_day_checks(self):
        # Weekend window ends at 22:30 UTC = 06:30 HKT the next morning.
        self.assertEqual(
            pm.format_hkt(datetime(2026, 12, 11, 22, 30, tzinfo=timezone.utc)),
            "2026-12-12 06:30:00+08:00",
        )
        # Midweek window starts at 17:00 UTC = 01:00 HKT the next calendar day.
        self.assertEqual(
            pm.format_hkt(datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc)),
            "2026-12-09 01:00:00+08:00",
        )
        # Weekday checks stay on the same HKT date: 04:00 UTC = 12:00, 10:00 UTC = 18:00.
        self.assertEqual(
            pm.format_hkt(datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc)),
            "2026-12-07 12:00:00+08:00",
        )
        self.assertEqual(
            pm.format_hkt(datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)),
            "2026-12-07 18:00:00+08:00",
        )

    def test_game_start_time_offset_parses_and_old_kickoffs_drop(self):
        kickoff = pm.parse_kickoff("2026-12-12 15:00:00+00")
        self.assertIsNotNone(kickoff)
        self.assertEqual(pm.format_hkt(kickoff), "2026-12-12 23:00:00+08:00")
        now = datetime(2026, 12, 12, 22, 0, tzinfo=timezone.utc)
        recent = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)
        stale = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)
        self.assertTrue(pm.kickoff_in_snapshot_window(recent, now))
        self.assertFalse(pm.kickoff_in_snapshot_window(stale, now))

    def test_each_match_has_its_own_cap(self):
        now = datetime(2026, 12, 10, 12, 0, tzinfo=pm.HKT)
        events = []
        for slug, labels in (
            ("epl-a-b-2026-12-12-more-markets", ("A (-1.5)", "B (-1.5)", "A (-2.5)")),
            ("epl-c-d-2026-12-12-more-markets", ("C (-1.5)", "D (-1.5)")),
        ):
            events.append(
                {
                    "slug": slug,
                    "closed": False,
                    "startTime": "2026-12-12T15:00:00Z",
                    "_league": "English Premier League",
                    "teams": [
                        {"ordering": "home", "name": "Home"},
                        {"ordering": "away", "name": "Away"},
                    ],
                    "markets": [
                        make_market(liquidity=1000 - index, label=label)
                        for index, label in enumerate(labels)
                    ],
                }
            )
        rows = pm.collect_snapshot_rows(events, "2026-12-10 12:00:00+08:00", now)
        # First match: 999/1000 = 99.9% so two lines; 998 is third and dropped.
        # Second match: 999/1000 keeps two. Four rows total.
        self.assertEqual(len(rows), 4)
        ranks = [row["流動性排名(1/2)"] for row in rows]
        self.assertEqual(ranks.count("1"), 2)
        self.assertEqual(ranks.count("2"), 2)


if __name__ == "__main__":
    unittest.main()
