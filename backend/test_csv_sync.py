"""CSV 同步协议测试：全部使用临时 CSV 和 SQLite，不修改项目源数据。"""

import copy
import csv
import hashlib
import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import app as backend


class CsvSyncTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(backend.app.config, {"DATA_STORAGE": "sqlite"}))
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.source = self.root / "source.csv"
        self.database = self.root / "snapshot.db"
        self.original_paths = backend.DATA_PATH, backend.DB_PATH
        self.original_testing = backend.app.config["TESTING"]
        backend.DATA_PATH, backend.DB_PATH = str(self.source), str(self.database)
        backend.app.config["TESTING"] = True
        self.client = backend.app.test_client()
        self.rows = [
            self.row("R001", "营业收入", "1000"),
            self.row("R002", "门店销售额GMV", "2500"),
            self.row("R003", "期末门店数", "10", **{
                "期间类型": "时点", "期间开始": "2026-06-30", "期间结束": "2026-06-30", "单位": "家",
            }),
            self.row("R004", "营业收入", "8000", **{
                "年份": "2025", "季度": "", "期间类型": "年度", "期间开始": "2025-01-01", "期间结束": "2025-12-31",
            }),
        ]
        self.write_source(self.rows)

    def tearDown(self):
        backend.DATA_PATH, backend.DB_PATH = self.original_paths
        backend.app.config["TESTING"] = self.original_testing
        directory = os.path.realpath(self.directory.name) + os.sep
        for key in list(backend._SYNC_CACHE):
            if key[0].startswith(directory) or key[1].startswith(directory):
                backend._SYNC_CACHE.pop(key)
        self.directory.cleanup()

    def row(self, record_id, metric, value, **overrides):
        row = {column: "" for column in backend.CSV_COLUMNS}
        row.update({
            "记录ID": record_id, "品牌": "测试品牌", "数据范围": "测试披露", "年份": "2026", "季度": "2",
            "期间类型": "季度", "期间开始": "2026-04-01", "期间结束": "2026-06-30", "地区": "全球",
            "经营模式": "全部", "细分维度": "汇总", "细分对象": "全部", "指标": metric,
            "统计性质": "期间发生额", "数值": value, "数值关系": "披露值", "单位": "人民币元",
            "数据状态": "测试披露", "审计及披露性质": "测试", "来源标题": "测试来源", "备注": "测试备注",
        })
        row.update(overrides)
        return row

    def csv_bytes(self, rows, columns=None):
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=columns or backend.CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        return buffer.getvalue().encode("utf-8-sig")

    def write_source(self, rows, columns=None):
        self.source.write_bytes(self.csv_bytes(rows, columns))

    def version(self):
        response = self.client.get("/api/data-version")
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response.get_json()

    def dashboard(self, **parameters):
        response = self.client.get("/api/dashboard", query_string=parameters)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response.get_json()

    def db_rows(self):
        with sqlite3.connect(self.database) as conn:
            return conn.execute('SELECT * FROM sales_data ORDER BY "记录ID"').fetchall()

    def test_version_route_and_dashboard_share_content_hash(self):
        version = self.version()
        self.assertEqual(version["version"], hashlib.sha256(self.source.read_bytes()).hexdigest())
        self.assertEqual(version["row_count"], 4)
        self.assertTrue(version["updated_at"])
        payload = self.dashboard()
        self.assertEqual(payload["meta"]["data_version"], version["version"])
        self.assertEqual(payload["meta"]["source_updated_at"], version["updated_at"])
        self.assertEqual(payload["summary"]["revenue"]["value"], 1000)
        self.assertEqual(backend.import_csv(verbose=False), 4)

    def test_add_update_delete_snapshot_without_touching_other_tables(self):
        before = self.version()
        with sqlite3.connect(self.database) as conn:
            conn.execute("CREATE TABLE user_notes (note TEXT)")
            conn.execute("INSERT INTO user_notes VALUES ('keep me')")
            schema = conn.execute("PRAGMA table_info(sales_data)").fetchall()
        rows = copy.deepcopy(self.rows)
        rows[0]["数值"] = "1450"
        rows.append(self.row("R005", "净利润", "100"))
        self.write_source(rows)
        changed = self.version()
        self.assertNotEqual(before["version"], changed["version"])
        self.assertEqual(changed["row_count"], 5)
        self.assertEqual(self.dashboard()["summary"]["revenue"]["value"], 1450)
        self.assertEqual(self.dashboard()["summary"]["net_profit"]["value"], 100)

        self.write_source([row for row in rows if row["记录ID"] != "R002"])
        deleted = self.version()
        self.assertEqual(deleted["row_count"], 4)
        self.assertIsNone(self.dashboard()["summary"]["gmv"]["value"])
        with sqlite3.connect(self.database) as conn:
            self.assertEqual(conn.execute("SELECT * FROM user_notes").fetchall(), [("keep me",)])
            self.assertEqual(conn.execute("PRAGMA table_info(sales_data)").fetchall(), schema)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM sales_data WHERE "记录ID" = ?', ("R002",)).fetchone()[0], 0)

    def test_unchanged_or_identical_content_does_not_rewrite_database(self):
        initial = self.version()
        before_stat = self.database.stat()
        with mock.patch.object(backend, "write_snapshot", wraps=backend.write_snapshot) as write:
            self.assertEqual(self.version()["version"], initial["version"])
            self.dashboard()
            self.write_source(self.rows)
            self.assertEqual(self.version()["version"], initial["version"])
            write.assert_not_called()
        self.assertEqual(self.database.stat().st_mtime_ns, before_stat.st_mtime_ns)

    def test_same_size_and_restored_mtime_change_is_detected(self):
        previous = self.version()
        stat = self.source.stat()
        rows = copy.deepcopy(self.rows)
        rows[0]["数值"] = "9000"  # 与旧值同样长度
        self.write_source(rows)
        os.utime(self.source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.source.stat().st_size, stat.st_size)
        self.assertNotEqual(self.version()["version"], previous["version"])
        self.assertEqual(self.dashboard()["summary"]["revenue"]["value"], 9000)

    def test_reordered_headers_preserve_schema_and_column_values(self):
        self.version()
        with sqlite3.connect(self.database) as conn:
            before = conn.execute("PRAGMA table_info(sales_data)").fetchall()
        self.write_source(self.rows, columns=list(reversed(backend.CSV_COLUMNS)))
        self.version()
        with sqlite3.connect(self.database) as conn:
            after = conn.execute("PRAGMA table_info(sales_data)").fetchall()
            row = conn.execute('SELECT "记录ID", "指标", "数值", "年份" FROM sales_data WHERE "记录ID" = ?', ("R001",)).fetchone()
        self.assertEqual(after, before)
        self.assertEqual(row, ("R001", "营业收入", 1000, 2026))

    def test_invalid_snapshots_never_pollute_last_valid_database(self):
        initial = self.version()
        previous_rows = self.db_rows()
        header = self.csv_bytes([])
        malformed = [
            b"", header, b"\xff",
            header + b'"unterminated',
            header + b"only-one-column\r\n",
            self.csv_bytes(self.rows, columns=backend.CSV_COLUMNS[:-1]),
        ]
        duplicate_headers = backend.CSV_COLUMNS[:-1] + [backend.CSV_COLUMNS[0]]
        malformed.append((",".join(duplicate_headers) + "\n").encode("utf-8"))
        changed_then_duplicate = copy.deepcopy(self.rows)
        changed_then_duplicate[0]["数值"] = "9999"
        changed_then_duplicate.append(copy.deepcopy(changed_then_duplicate[0]))
        malformed.append(self.csv_bytes(changed_then_duplicate))
        for field, value in [
            ("记录ID", " "), ("年份", "2026.5"), ("年份", "10000"),
            ("季度", "5"), ("季度", ""), ("数值", "NaN"), ("数值", "Infinity"),
            ("数值", "-inf"), ("数值", "1e9999"), ("期间开始", "2026-01-01"),
            ("期间结束", "2026-06-31"),
        ]:
            rows = copy.deepcopy(self.rows)
            rows[0][field] = value
            malformed.append(self.csv_bytes(rows))
        for content in malformed:
            with self.subTest(content=content[:70]):
                self.source.write_bytes(content)
                for route in ("/api/data-version", "/api/dashboard"):
                    response = self.client.get(route)
                    self.assertEqual(response.status_code, 422, response.get_json())
                    self.assertEqual(response.get_json()["error"]["code"], "csv_invalid")
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(self.db_rows(), previous_rows)
        self.write_source(self.rows)
        self.assertEqual(self.version()["version"], initial["version"])

    def test_missing_and_actively_changing_source_keep_snapshot(self):
        self.version()
        previous = self.db_rows()
        self.source.unlink()
        response = self.client.get("/api/data-version")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error"]["code"], "source_unavailable")
        self.assertEqual(self.db_rows(), previous)

        changed = copy.deepcopy(self.rows)
        changed[0]["数值"] = "2000"
        self.write_source(changed)
        changed_again = copy.deepcopy(changed)
        changed_again[0]["数值"] = "3000"
        with mock.patch.object(backend.time, "sleep", side_effect=lambda _: self.write_source(changed_again)):
            response = self.client.get("/api/data-version")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error"]["code"], "csv_changing")
        self.assertEqual(self.db_rows(), previous)
        self.version()
        self.assertEqual(self.dashboard()["summary"]["revenue"]["value"], 3000)

    def test_database_failure_rolls_back_earlier_updates(self):
        self.version()
        previous = self.db_rows()
        with sqlite3.connect(self.database) as conn:
            conn.execute('CREATE TRIGGER reject_new BEFORE INSERT ON sales_data WHEN NEW."记录ID" = \'R_NEW\' BEGIN SELECT RAISE(ABORT, \'blocked\'); END')
        rows = copy.deepcopy(self.rows)
        rows[0]["数值"] = "9999"
        rows.append(self.row("R_NEW", "净利润", "200"))
        self.write_source(rows)
        response = self.client.get("/api/data-version")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error"]["code"], "database_unavailable")
        self.assertEqual(self.db_rows(), previous)

    def test_cache_isolated_by_csv_and_database_paths(self):
        first = self.version()
        first_paths = backend.DATA_PATH, backend.DB_PATH
        other_source = self.root / "other.csv"
        other_source.write_bytes(self.csv_bytes([self.row("OTHER", "营业收入", "9876")]))
        backend.DATA_PATH, backend.DB_PATH = str(other_source), str(self.root / "other.db")
        second = self.version()
        self.assertNotEqual(second["version"], first["version"])
        self.assertEqual(second["row_count"], 1)
        self.assertEqual(self.dashboard()["summary"]["revenue"]["value"], 9876)
        backend.DATA_PATH, backend.DB_PATH = first_paths
        self.assertEqual(self.version()["version"], first["version"])
        self.assertEqual(self.dashboard()["summary"]["revenue"]["value"], 1000)

    def test_all_record_scope_exposes_special_period_and_all_original_fields(self):
        special = self.row("SPECIAL", "开业首日销售杯数", "88", **{
            "期间类型": "开业首日", "期间开始": "", "期间结束": "2026-05-21", "地区": "海外",
            "细分维度": "门店", "细分对象": "测试单店", "单位": "杯", "原文疑点值": "原文示例",
        })
        self.write_source(self.rows + [special])
        selected = self.dashboard()
        all_rows = self.dashboard(record_scope="all")
        self.assertNotIn("SPECIAL", [row["id"] for row in selected["records"]])
        record = next(row for row in all_rows["records"] if row["id"] == "SPECIAL")
        self.assertEqual(len(record), 27)
        self.assertEqual(record["data_range"], "测试披露")
        self.assertEqual(record["original_suspect_value"], "原文示例")
        self.assertEqual(all_rows["meta"]["record_scope"], "all")
        self.assertEqual(all_rows["meta"]["records_count"], 5)
        self.assertEqual(all_rows["summary"], selected["summary"])
        response = self.client.get("/api/dashboard?record_scope=invalid")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"]["field"], "record_scope")

    def test_default_filters_follow_removed_values(self):
        self.version()
        rows = [self.row("NEW", "直营门店收入", "300", **{"地区": "大中华区", "经营模式": "直营"})]
        self.write_source(rows)
        payload = self.dashboard()
        self.assertEqual(payload["filters"]["selected"], {"period": "2026-Q2", "region": "大中华区", "mode": "直营"})
        self.assertEqual(payload["filters"]["regions"], [{"value": "大中华区", "label": "大中华区"}])
        self.assertEqual(payload["filters"]["modes"], [{"value": "直营", "label": "直营"}])
        for key, value in (("period", "2025"), ("region", "全球"), ("mode", "全部")):
            response = self.client.get("/api/dashboard", query_string={key: value})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.get_json()["error"]["field"], key)

    def test_only_explicit_comparable_total_volume_enters_summary(self):
        product = self.row("PRODUCT", "总销量", "2000000", **{
            "细分维度": "产品", "细分对象": "单款产品", "单位": "杯",
        })
        cumulative = self.row("CUMULATIVE", "总销量", "9999999", **{
            "期间类型": "跨年累计", "期间开始": "2021-01-01", "单位": "杯",
        })
        self.write_source(self.rows + [product, cumulative])
        self.assertIsNone(self.dashboard()["summary"]["volume"]["value"])
        total = self.row("TOTAL", "总销量", "123456", **{"单位": "杯", "备注": "明确披露全品牌季度总杯量"})
        self.write_source(self.rows + [product, cumulative, total])
        volume = self.dashboard()["summary"]["volume"]
        self.assertEqual(volume["value"], 123456)
        self.assertEqual(volume["note"], "明确披露全品牌季度总杯量")
        total["单位"] = "杯/店/日"
        self.write_source(self.rows + [product, cumulative, total])
        self.assertIsNone(self.dashboard()["summary"]["volume"]["value"])


if __name__ == "__main__":
    unittest.main()
