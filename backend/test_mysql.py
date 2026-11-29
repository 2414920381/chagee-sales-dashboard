"""Integration tests for an empty MySQL database named by MYSQL_TEST_DATABASE."""

import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import app as backend
from backend.mysql_storage import connect_mysql


@unittest.skipUnless(os.environ.get("MYSQL_TEST_DATABASE"), "需要独立的空 MySQL 测试数据库")
class MySQLIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.dict(os.environ, {"MYSQL_DATABASE": os.environ["MYSQL_TEST_DATABASE"]}))
        cls.enterClassContext(patch.dict(backend.app.config, {"DATA_STORAGE": "mysql", "TESTING": True}))
        with connect_mysql() as conn, conn.cursor() as cursor:
            cursor.execute("SHOW TABLES")
            if cursor.fetchone():
                raise RuntimeError("MYSQL_TEST_DATABASE 必须是空数据库")
        cls.addClassCleanup(cls.drop_test_tables)

    @staticmethod
    def drop_test_tables():
        with connect_mysql() as conn, conn.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS sales_data, dashboard_sync_state, sample_orders, snapshot_test_notes")

    def write_csv(self, path, records):
        with path.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=backend.CSV_COLUMNS)
            writer.writeheader()
            for record_id, value in records:
                writer.writerow({
                    "记录ID": record_id, "品牌": "测试品牌", "年份": "2025", "季度": "4", "期间类型": "季度",
                    "期间开始": "2025-10-01", "期间结束": "2025-12-31", "地区": "全球", "经营模式": "全部",
                    "细分维度": "汇总", "细分对象": "全部", "指标": "营业收入", "数值": value, "单位": "人民币元",
                })

    def test_snapshot_update_and_delete_roll_back_with_its_version(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        source = Path(directory) / "disclosures.csv"
        self.enterContext(patch.object(backend, "DATA_PATH", str(source)))
        client = backend.app.test_client()
        self.write_csv(source, [("R1", 120), ("R2", 200)])
        initial = client.get("/api/dashboard")
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json["meta"]["storage"], "mysql")
        initial_version = initial.json["meta"]["data_version"]

        with connect_mysql() as conn, conn.cursor() as cursor:
            cursor.execute("CREATE TABLE snapshot_test_notes (note VARCHAR(16) NOT NULL)")
            cursor.execute("INSERT INTO snapshot_test_notes VALUES ('keep')")
            cursor.execute(
                "CREATE TRIGGER snapshot_test_reject BEFORE INSERT ON sales_data FOR EACH ROW "
                "BEGIN IF NEW.`记录ID` = 'R3' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'test'; END IF; END"
            )

        self.write_csv(source, [("R1", 500), ("R3", 400)])
        rejected = client.get("/api/data-version")
        self.assertEqual(rejected.status_code, 503)
        self.assertEqual(rejected.json["error"]["code"], "database_unavailable")
        with connect_mysql() as conn, conn.cursor() as cursor:
            self.assertEqual(self.saved_values(cursor), [("R1", 120), ("R2", 200)])
            cursor.execute("SELECT source_hash FROM dashboard_sync_state")
            self.assertEqual(cursor.fetchone()["source_hash"], initial_version)
            cursor.execute("DROP TRIGGER snapshot_test_reject")

        updated = client.get("/api/data-version")
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json["row_count"], 2)
        self.assertNotEqual(updated.json["version"], initial_version)
        self.assertEqual(updated.json, client.get("/api/data-version").json)
        with connect_mysql() as conn, conn.cursor() as cursor:
            self.assertEqual(self.saved_values(cursor), [("R1", 500), ("R3", 400)])
            cursor.execute("SELECT note FROM snapshot_test_notes")
            self.assertEqual(cursor.fetchone()["note"], "keep")

    @staticmethod
    def saved_values(cursor):
        cursor.execute("SELECT `记录ID` AS id, `数值` AS value FROM sales_data ORDER BY `记录ID`")
        return [(row["id"], row["value"]) for row in cursor.fetchall()]

    def test_sample_order_breakdowns_reconcile_in_both_databases(self):
        client = backend.app.test_client()
        response = client.get("/api/orders", query_string={"year": "2025", "city": "成都"})
        self.assertEqual(response.status_code, 200)
        payload = response.json
        self.assertEqual(payload["meta"]["storage"], "mysql")
        self.assertEqual(payload["source"], "synthetic")
        self.assertEqual(payload["summary"]["cups"], 1494)
        self.assertEqual(payload["summary"]["member_orders"], 680)
        self.assertEqual(len(payload["filters"]["cities"]), 15)
        self.assertEqual(len(payload["heatmap"]), 8)
        self.assertTrue(all(row["city"] == "成都" for row in payload["heatmap"]))
        for rows in payload["views"].values():
            for metric, total in payload["summary"].items():
                self.assertEqual(sum(row[metric] for row in rows), total)
        self.assertEqual(sum(row["cups"] for row in payload["heatmap"]), payload["summary"]["cups"])

        with tempfile.TemporaryDirectory() as directory:
            database = str(Path(directory) / "orders.db")
            with patch.dict(backend.app.config, {"DATA_STORAGE": "sqlite"}), patch.object(backend, "DB_PATH", database):
                response = client.get("/api/orders", query_string={"year": "2025", "city": "成都"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json["meta"]["storage"], "sqlite")
                self.assertEqual(response.json["summary"], payload["summary"])
                invalid = client.get("/api/orders", query_string={"city": "无效地区"})
                self.assertEqual(invalid.status_code, 400)
                self.assertEqual(invalid.json["error"]["field"], "city")
