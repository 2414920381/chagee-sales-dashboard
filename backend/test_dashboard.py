"""经营数据接口的固定口径回归；CSV 和数据库均在临时目录。

只保存覆盖测试所需的原始字段快照，不读取用户会持续更新的 CSV。
这些记录仅供测试，不代表当前数据文件的内容或披露完整性。
"""

import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import app as backend


FIXTURE_FIELDS = (
    "记录ID", "品牌", "数据范围", "年份", "季度", "期间类型", "期间开始", "期间结束",
    "地区", "经营模式", "细分维度", "细分对象", "指标", "统计性质", "数值", "数值关系",
    "单位", "数据状态", "审计及披露性质", "计算公式", "来源标题", "来源网址",
    "来源发布日期", "来源定位", "检索日期", "原文疑点值", "备注",
)

# 记录ID、年份、季度、期间类型、地区、模式、指标、数值、单位。
# 固定这些口径关键值，避免真实数据增加、删除或修订后使回归测试漂移。
FIXTURE_RECORDS = (
    ("CHA00003", "2023", "1", "季度", "中国其他地区", "全部", "单店月均GMV", "", "人民币元/店/月"),
    ("CHA00018", "2023", "1", "季度", "全球", "全部", "营业收入", "417027000", "人民币元"),
    ("CHA00046", "2023", "2", "季度", "全球", "全部", "营业收入", "732385000", "人民币元"),
    ("CHA00074", "2023", "3", "季度", "全球", "全部", "营业收入", "1443711000", "人民币元"),
    ("CHA00114", "2023", "", "年度", "全球", "全部", "营业收入", "4640171000", "人民币元"),
    ("CHA00117", "2023", "", "年度", "全球", "全部", "门店销售额GMV", "10792800000", "人民币元"),
    ("CHA00135", "2023", "4", "季度", "全球", "全部", "营业收入", "2047048000", "人民币元"),
    ("CHA00148", "2023", "4", "时点", "新加坡", "全部", "期末门店数", "11", "家"),
    ("CHA00185", "2024", "1", "季度", "全球", "全部", "营业收入", "2506571000", "人民币元"),
    ("CHA00253", "2024", "2", "季度", "全球", "全部", "营业收入", "3023337000", "人民币元"),
    ("CHA00307", "2024", "3", "季度", "全球", "全部", "营业收入", "3541248000", "人民币元"),
    ("CHA00378", "2024", "", "年度", "全球", "全部", "营业收入", "12405582000", "人民币元"),
    ("CHA00382", "2024", "", "年度", "全球", "全部", "门店销售额GMV", "29457700000", "人民币元"),
    ("CHA00415", "2024", "4", "季度", "全球", "全部", "营业收入", "3334426000", "人民币元"),
    ("CHA00424", "2024", "4", "时点", "全球", "全部", "期末门店数", "6440", "家"),
    ("CHA00435", "2024", "4", "时点", "新加坡", "全部", "期末门店数", "6", "家"),
    ("CHA00475", "2025", "1", "季度", "全球", "全部", "营业收入", "3392711000", "人民币元"),
    ("CHA00551", "2025", "2", "季度", "全球", "全部", "营业收入", "3331881000", "人民币元"),
    ("CHA00608", "2025", "3", "季度", "全球", "全部", "营业收入", "3208330000", "人民币元"),
    ("CHA00700", "2025", "4", "季度", "全球", "全部", "净利润", "33935000", "人民币元"),
    ("CHA00703", "2025", "4", "季度", "中国其他地区", "全部", "单店月均GMV", "304000", "人民币元/店/月"),
    ("CHA00704", "2025", "4", "季度", "中部地区", "全部", "单店月均GMV", "264000", "人民币元/店/月"),
    ("CHA00705", "2025", "4", "季度", "华东地区", "全部", "单店月均GMV", "353000", "人民币元/店/月"),
    ("CHA00706", "2025", "4", "季度", "华南地区", "全部", "单店月均GMV", "459000", "人民币元/店/月"),
    ("CHA00708", "2025", "4", "季度", "西南地区", "全部", "单店月均GMV", "313000", "人民币元/店/月"),
    ("CHA00712", "2025", "4", "季度", "全球", "全部", "同店GMV同比增长率", "-25.5", "%"),
    ("CHA00721", "2025", "4", "季度", "全球", "直营", "直营门店收入", "539609000", "人民币元"),
    ("CHA00729", "2025", "4", "季度", "全球", "全部", "营业收入", "2974485000", "人民币元"),
    ("CHA00735", "2025", "4", "季度", "全球", "全部", "门店销售额GMV", "7322900000", "人民币元"),
    ("CHA00738", "2025", "4", "时点", "中国其他地区", "全部", "期末门店数", "1179", "家"),
    ("CHA00739", "2025", "4", "时点", "中部地区", "全部", "期末门店数", "1330", "家"),
    ("CHA00740", "2025", "4", "时点", "全球", "全部", "期末门店数", "7453", "家"),
    ("CHA00741", "2025", "4", "时点", "全球", "加盟", "期末门店数", "6838", "家"),
    ("CHA00742", "2025", "4", "时点", "全球", "直营", "期末门店数", "615", "家"),
    ("CHA00743", "2025", "4", "时点", "华东地区", "全部", "期末门店数", "2124", "家"),
    ("CHA00744", "2025", "4", "时点", "华南地区", "全部", "期末门店数", "1114", "家"),
    ("CHA00749", "2025", "4", "时点", "新加坡", "全部", "期末门店数", "33", "家"),
    ("CHA00756", "2025", "4", "时点", "西南地区", "全部", "期末门店数", "1361", "家"),
    ("CHA00780", "2026", "1", "季度", "全球", "全部", "营业收入", "3546001000", "人民币元"),
    ("CHA00838", "2026", "2", "季度", "全球", "全部", "营业收入", "3414604000", "人民币元"),
    ("CHA00843", "2026", "2", "季度", "全球", "全部", "门店销售额GMV", "7660300000", "人民币元"),
    ("CHA00844", "2026", "2", "季度", "大中华区", "全部", "门店销售额GMV", "7156300000", "人民币元"),
    ("CHA00845", "2026", "2", "季度", "海外", "全部", "门店销售额GMV", "504000000", "人民币元"),
    ("CHA00846", "2026", "2", "时点", "全球", "全部", "期末门店数", "7639", "家"),
    ("CHA00849", "2026", "2", "时点", "大中华区", "全部", "期末门店数", "7240", "家"),
    ("CHA00852", "2026", "2", "时点", "海外", "全部", "期末门店数", "399", "家"),
)


def fixture_rows():
    """将最少的固定字段补成应用所读取的 27 列 CSV，不访问真实数据。"""
    rows = []
    quarter_ends = ("03-31", "06-30", "09-30", "12-31")
    for record_id, year, quarter, kind, region, mode, metric, value, unit in FIXTURE_RECORDS:
        if kind == "年度":
            start, end = f"{year}-01-01", f"{year}-12-31"
        else:
            quarter_number = int(quarter)
            end = f"{year}-{quarter_ends[quarter_number - 1]}"
            start = end if kind == "时点" else f"{year}-{(quarter_number - 1) * 3 + 1:02d}-01"
        row = dict.fromkeys(FIXTURE_FIELDS, "")
        row.update({
            "记录ID": record_id, "品牌": "霸王茶姬", "数据范围": "测试专用固定快照",
            "年份": year, "季度": quarter, "期间类型": kind, "期间开始": start, "期间结束": end,
            "地区": region, "经营模式": mode, "细分维度": "汇总", "细分对象": "全部",
            "指标": metric, "数值": value, "单位": unit,
            "统计性质": "期末存量" if kind == "时点" else "期间发生额",
            "数据状态": "公开披露" if value else "未披露或不适用",
            "来源标题": "固定测试fixture", "备注": "仅供自动化测试，不用于生产数据展示。",
        })
        rows.append(row)
    return rows


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.dict(backend.app.config, {"DATA_STORAGE": "sqlite"}))
        cls.directory = tempfile.TemporaryDirectory()
        cls.original_db_path = backend.DB_PATH
        cls.original_data_path = backend.DATA_PATH
        cls.original_testing = backend.app.config["TESTING"]
        cls.addClassCleanup(cls.directory.cleanup)
        cls.addClassCleanup(setattr, backend, "DB_PATH", cls.original_db_path)
        cls.addClassCleanup(setattr, backend, "DATA_PATH", cls.original_data_path)
        cls.addClassCleanup(backend.app.config.__setitem__, "TESTING", cls.original_testing)

        cls.rows = fixture_rows()
        cls.fixture_count = len(cls.rows)
        backend.DATA_PATH = str(Path(cls.directory.name) / "test.csv")
        backend.DB_PATH = str(Path(cls.directory.name) / "test.db")
        with open(backend.DATA_PATH, "w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=FIXTURE_FIELDS)
            writer.writeheader()
            writer.writerows(cls.rows)
        backend.import_csv(verbose=False)
        backend.app.config["TESTING"] = True
        cls.client = backend.app.test_client()

    def payload(self, **parameters):
        response = self.client.get("/api/dashboard", query_string=parameters)
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_default_is_latest_complete_regional_quarter(self):
        payload = self.payload()
        self.assertEqual(payload["filters"]["selected"]["period"], "2025-Q4")
        self.assertEqual(payload["meta"]["latest_period"], "2026-Q2")
        self.assertEqual(payload["meta"]["region_latest_period"], "2025-Q4")
        summary = payload["summary"]
        self.assertEqual(summary["revenue"]["value"], 2974485000)
        self.assertEqual(summary["revenue"]["record_id"], "CHA00729")
        self.assertEqual(summary["gmv"]["value"], 7322900000)
        self.assertEqual(summary["stores"]["value"], 7453)
        self.assertEqual(summary["net_profit"]["value"], 33935000)
        self.assertIsNone(summary["volume"]["value"])
        self.assertEqual(len(payload["regions"]), 5)
        self.assertEqual(sum(item["stores"] for item in payload["regions"]), 7108)

    def test_annual_uses_annual_record_and_year_end_stock(self):
        payload = self.payload(period="2024")
        self.assertEqual(payload["summary"]["revenue"]["value"], 12405582000)
        self.assertEqual(payload["summary"]["revenue"]["record_id"], "CHA00378")
        self.assertEqual(payload["summary"]["gmv"]["value"], 29457700000)
        self.assertEqual(payload["summary"]["stores"]["value"], 6440)
        self.assertEqual(payload["trend"]["period_type"], "年度")
        self.assertEqual([item["period"] for item in payload["trend"]["points"]], ["2023", "2024"])
        self.assertTrue(all(row["period_type"] in ("年度", "时点") for row in payload["records"]))
        self.assertTrue(all(row["period_end"] == "2024-12-31" for row in payload["records"]))

    def test_yoy_is_same_quarter_previous_year_in_percent_units(self):
        payload = self.payload(period="2025-Q4")
        expected = round((2974485000 / 3334426000 - 1) * 100, 2)
        self.assertEqual(payload["summary"]["revenue"]["yoy"], expected)
        self.assertEqual(expected, -10.79)
        self.assertEqual(payload["summary"]["same_store_growth"]["value"], -25.5)
        self.assertIsNone(payload["summary"]["same_store_growth"]["yoy"])
        self.assertIsNone(self.payload(period="2023-Q1")["summary"]["revenue"]["yoy"])

    def test_region_financials_do_not_fall_back_to_global(self):
        payload = self.payload(period="2025-Q4", region="华东地区")
        for metric in ("revenue", "gmv", "net_profit", "volume"):
            self.assertIsNone(payload["summary"][metric]["value"])
        self.assertEqual(payload["summary"]["stores"]["value"], 2124)
        self.assertEqual(payload["summary"]["avg_gmv"]["value"], 353000)
        self.assertTrue(all(row["region"] == "华东地区" for row in payload["records"]))
        self.assertEqual(payload["revenue_breakdown"], [])
        self.assertEqual(payload["regions"], self.payload(period="2025-Q4")["regions"])

    def test_business_mode_uses_mode_revenue_and_no_gmv_proxy(self):
        payload = self.payload(period="2025-Q4", mode="直营")
        self.assertEqual(payload["summary"]["revenue"]["label"], "直营门店收入")
        self.assertEqual(payload["summary"]["revenue"]["value"], 539609000)
        self.assertEqual(payload["summary"]["stores"]["value"], 615)
        self.assertIsNone(payload["summary"]["gmv"]["value"])
        self.assertIsNone(payload["summary"]["net_profit"]["value"])
        self.assertEqual([item["mode"] for item in payload["revenue_breakdown"]], ["直营"])
        self.assertTrue(all(row["mode"] == "直营" for row in payload["records"]))

    def test_latest_quarter_regional_gaps_are_not_backfilled(self):
        payload = self.payload(period="2026-Q2")
        self.assertEqual(payload["summary"]["gmv"]["value"], 7660300000)
        self.assertEqual(payload["summary"]["stores"]["value"], 7639)
        self.assertTrue(all(item["stores"] is None and item["avg_gmv"] is None for item in payload["regions"]))
        self.assertEqual(sum(item["value"] for item in payload["gmv_breakdown"]), 7660300000)
        self.assertAlmostEqual(sum(item["share"] for item in payload["gmv_breakdown"]), 100, places=2)

    def test_valid_but_unreported_combination_is_empty(self):
        payload = self.payload(period="2025-Q4", region="华东地区", mode="直营")
        self.assertEqual(payload["meta"]["matched_count"], 0)
        self.assertEqual(payload["records"], [])
        self.assertEqual(payload["trend"]["points"], [])
        self.assertTrue(all(item["value"] is None for item in payload["summary"].values()))

    def test_sparse_disclosures_keep_null_quarters_between_year_ends(self):
        payload = self.payload(period="2025-Q4", region="新加坡")
        points = payload["trend"]["points"]
        expected_periods = [f"{year}-Q{quarter}" for year in (2023, 2024, 2025) for quarter in (1, 2, 3, 4)]
        self.assertEqual([point["period"] for point in points], expected_periods)
        self.assertEqual(
            [point["period"] for point in points if point["stores"] is not None],
            ["2023-Q4", "2024-Q4", "2025-Q4"],
        )
        self.assertTrue(all(point["stores"] is None for point in points if not point["period"].endswith("Q4")))
        self.assertTrue(all(point["gmv"] is None and point["revenue"] is None for point in points))

    def test_invalid_filters_are_json_errors(self):
        for field, value in (("period", "2099-Q1"), ("region", "不存在的地区"), ("mode", "不存在的模式")):
            response = self.client.get("/api/dashboard", query_string={field: value})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.get_json()["error"]["field"], field)

    def test_import_is_repeatable_and_preserves_unknown_values(self):
        self.assertEqual(backend.import_csv(verbose=False), self.fixture_count)
        self.assertEqual(backend.import_csv(verbose=False), self.fixture_count)
        expected_missing_values = sum(row["数值"] == "" for row in self.rows)
        expected_missing_quarters = sum(row["季度"] == "" for row in self.rows)
        with sqlite3.connect(backend.DB_PATH) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM sales_data WHERE "数值" IS NULL').fetchone()[0], expected_missing_values)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM sales_data WHERE "季度" IS NULL').fetchone()[0], expected_missing_quarters)
            self.assertEqual(conn.execute('SELECT COUNT(DISTINCT "记录ID") FROM sales_data').fetchone()[0], self.fixture_count)
            self.assertIsNone(conn.execute('SELECT "数值" FROM sales_data WHERE "记录ID" = ?', ("CHA00003",)).fetchone()[0])


if __name__ == "__main__":
    unittest.main()
