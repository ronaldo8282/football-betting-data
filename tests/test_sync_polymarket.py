"""Polymarket betting-log feed.

These tests build sheet rows in memory. They do not call Google or Polymarket.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sync_polymarket as pm

HKJC_ID = "1AZ97sWjCTJcFssnRZVnFC8xHOwns7MXs0GfzNoOaz94"
HEADER = list(pm.HEADER_NAMES)


def sheet_row(**kwargs):
    values = {name: "" for name in HEADER}
    values.update(kwargs)
    return [values[name] for name in HEADER]


def sample_log():
    return [
        HEADER,
        sheet_row(**{
            "日期": "2026-12-11",
            "開賽時間(HKT)": "04:00",
            "聯賽/組別": "UEC",
            "對賽組合 (主 vs 客)": "AC米蘭 vs 新特蘭",
            "推薦方向": "AC米蘭 主勝 (Moneyline)",
            "盤口": "-0.5",
            "參考賠率 (歐洲賠率)": "1.96",
            "盤口隱含勝率": "51.0%",
            "綜合評估勝率": "64.5%",
            "信心評級": "3★",
            "建議注碼(單位)": "1.0",
            "賽果比分": "3-0",
            "盤路結果 (贏/輸/取消50-50)": "贏",
            "淨盈虧(單位)": "0.96",
            "狀態": "已結算",
            "核心依據備註": "【賽前】Elo 主勝。70/30泊松λ=1.78。馬會賠率。SofaScore 數據。模型看好。EV 正。",
            "更新時間 (HKT)": "2026-12-11 12:28 HKT",
            "AI 模型": "Gemini",
            "賽果結算備註": "完場 3-0",
            "Polymarket 報價頁": "https://polymarket.us/sports/uel/uel-amc-sun-2026-12-10",
        }),
        sheet_row(**{
            "日期": "2026-12-11",
            "開賽時間(HKT)": "01:45",
            "聯賽/組別": "UEC",
            "對賽組合 (主 vs 客)": "馬賽 vs 切爾達",
            "推薦方向": "觀望｜模擬：馬賽 主勝",
            "盤口": "-0.5",
            "狀態": "觀望不計",
            "建議注碼(單位)": "0",
            "Polymarket 報價頁": "https://polymarket.us/sports/uel/uel-oml-rcdv-2026-12-10",
        }),
        sheet_row(**{
            "日期": "2026-12-12",
            "開賽時間(HKT)": "23:00",
            "聯賽/組別": "EPL",
            "對賽組合 (主 vs 客)": "利物浦 vs 列斯聯",
            "推薦方向": "利物浦 主勝 (Moneyline)",
            "盤口": "-0.5",
            "參考賠率 (歐洲賠率)": "2.00",
            "盤口隱含勝率": "50.0%",
            "綜合評估勝率": "54.0%",
            "信心評級": "2.5★",
            "建議注碼(單位)": "1.0",
            "賽果比分": "-",
            "盤路結果 (贏/輸/取消50-50)": "-",
            "淨盈虧(單位)": "0.00",
            "狀態": "待開賽",
            "核心依據備註": "列斯聯傷停。",
            "更新時間 (HKT)": "2026-12-12 10:52 HKT",
            "Polymarket 報價頁": "https://polymarket.com/event/epl-liv-lee-2026-12-12-more-markets",
        }),
        sheet_row(**{
            "日期": "2026-12-13",
            "開賽時間(HKT)": "01:30",
            "聯賽/組別": "EPL",
            "對賽組合 (主 vs 客)": "曼城 vs 車路士",
            "推薦方向": "曼城 主勝",
            "狀態": "觀望不計",
            "建議注碼(單位)": "1.0",
        }),
        sheet_row(**{
            "日期": "2026-12-13",
            "開賽時間(HKT)": "03:45",
            "對賽組合 (主 vs 客)": "不是網址 vs 測試",
            "推薦方向": "不是網址 主勝",
            "狀態": "待開賽",
            "建議注碼(單位)": "1",
            "參考賠率 (歐洲賠率)": "1.80",
            "Polymarket 報價頁": "https://example.com/event/nope",
        }),
    ]


class SyncPolymarketTests(unittest.TestCase):
    def test_sheet_ids_stay_separate(self):
        self.assertEqual(pm.SPREADSHEET_ID, "1ltKtdutd5CQa6rOISUM7ogYFAKM9TFewG--NyQsE-gA")
        self.assertNotEqual(pm.SPREADSHEET_ID, HKJC_ID)
        self.assertIn("投注追蹤記錄", pm.LOG_RANGE)
        self.assertNotIn("盤口快照", pm.LOG_RANGE)
        self.assertNotIn(HKJC_ID, pm.LOG_RANGE)

    def test_watch_rows_are_omitted_and_quotes_are_stored_urls(self):
        data = pm.build_data(sample_log())
        picks = [bet["pick"] for bet in data["bets"]]
        self.assertEqual(picks, [
            "AC米蘭 主勝 (Moneyline)",
            "利物浦 主勝 (Moneyline)",
            "不是網址 主勝",
        ])
        self.assertTrue(data["feed"]["wired"])
        self.assertEqual(data["source_spreadsheet_id"], pm.SPREADSHEET_ID)
        self.assertNotIn(HKJC_ID, json.dumps(data, ensure_ascii=False))
        self.assertEqual(data["stats"]["settled"], 1)
        self.assertEqual(data["stats"]["pending"], 2)
        self.assertEqual(data["stats"]["wins"], 1)
        self.assertEqual(data["stats"]["net_profit_units"], 0.96)
        self.assertEqual(data["last_updated"], "2026-12-12 10:52 HKT")

        settled = data["bets"][0]
        self.assertEqual(settled["status"], "settled")
        self.assertEqual(settled["score"], "3-0")
        self.assertEqual(settled["result"], "贏")
        self.assertEqual(settled["polymarket_url"],
                         "https://polymarket.us/sports/uel/uel-amc-sun-2026-12-10")
        self.assertNotIn("馬會", settled["reasoning_display"])
        self.assertIn("SofaScore", settled["reasoning_display"])
        self.assertNotIn("Elo", settled["reasoning_display"])
        self.assertNotIn("泊松", settled["reasoning_display"])
        self.assertNotIn("根據預測模型根據預測模型", settled["reasoning_display"])

        pending = data["bets"][1]
        self.assertEqual(pending["status"], "pending")
        self.assertIsNone(pending["profit_units"])
        self.assertEqual(
            pending["polymarket_url"],
            "https://polymarket.com/event/epl-liv-lee-2026-12-12-more-markets",
        )
        self.assertEqual(data["bets"][2]["polymarket_url"], "")
        self.assertNotIn("馬賽", picks)
        self.assertNotIn("曼城 主勝", picks)

    def test_display_keeps_separators_and_does_not_repeat_the_phrase(self):
        doubled = (
            "【賽前大名單階段｜Polymarket半盤】Elo 1837 vs 1720（Elo主勝64.7%）；"
            "70/30泊松λ=1.78/0.75（主勝66.9%）。"
        )
        glued = "70/30泊松λ=1.80/0.65（總λ=2.45，3.5細69.9%）。SofaScore 仍在。馬會刪去。"
        first, _ = pm.display_reasoning(doubled, "doubled")
        second, _ = pm.display_reasoning(glued, "glued")
        self.assertNotIn("根據預測模型根據預測模型", first)
        self.assertIn("預期入球總數=1.78/0.75", first)
        self.assertNotIn("根據預測模型根據預測模型", second)
        self.assertIn("預期入球總數=2.45，3.5細", second)
        self.assertNotIn("2.453.5", second)
        self.assertIn("SofaScore", second)
        self.assertNotIn("馬會", second)
        self.assertNotIn("Elo", first)
        self.assertNotIn("泊松", first)

    def test_quote_url_does_not_invent_an_event(self):
        us = "https://polymarket.us/sports/bun/bun-hsv-s04-2026-12-11"
        more = "https://polymarket.com/event/epl-liv-lee-2026-12-12-more-markets"
        self.assertEqual(pm.canonical_quote_url(us), us)
        self.assertEqual(pm.canonical_quote_url(more), more)
        self.assertEqual(pm.canonical_quote_url("https://example.com/event/abc"), "")
        self.assertEqual(pm.canonical_quote_url("not a url"), "")
        self.assertEqual(pm.canonical_quote_url(""), "")


if __name__ == "__main__":
    unittest.main()
