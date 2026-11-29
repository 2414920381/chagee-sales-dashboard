import csv
import calendar
import hashlib
import io
import math
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import date, datetime, timezone
from flask import Flask, jsonify, request, send_from_directory

if __package__:
    from . import mysql_storage, orders
else:
    import mysql_storage
    import orders

DataSyncError = mysql_storage.DataSyncError
app = Flask(__name__, static_folder="../frontend", static_url_path="")
app.json.ensure_ascii = False
app.config["DATA_STORAGE"] = os.environ.get("DATA_STORAGE", "sqlite").lower()

DATA_PATH = os.environ.get(
    "DISCLOSURE_CSV", os.path.join(os.path.dirname(__file__), "..", "data", "bawangchaji.csv")
)
DB_PATH = os.environ.get("SQLITE_PATH", os.path.join(os.path.dirname(__file__), "bawangchaji.db"))

# CSV 可重排列顺序，字段集合保持不变。
CSV_COLUMNS = [
    "记录ID", "品牌", "数据范围", "年份", "季度", "期间类型", "期间开始", "期间结束",
    "地区", "经营模式", "细分维度", "细分对象", "指标", "统计性质", "数值", "数值关系",
    "单位", "数据状态", "审计及披露性质", "计算公式", "来源标题", "来源网址",
    "来源发布日期", "来源定位", "检索日期", "原文疑点值", "备注",
]
COLUMN_TYPES = {"年份": "INTEGER", "季度": "INTEGER", "数值": "REAL"}
_SYNC_LOCK = threading.RLock()
_SYNC_CACHE = {}

CHINA_REGIONS = ["西南地区", "华东地区", "中部地区", "华南地区", "中国其他地区"]
MODES = ["全部", "加盟", "直营"]
METRICS = {
    "revenue": ("营业收入", "人民币元"),
    "gmv": ("门店销售额GMV", "人民币元"),
    "stores": ("期末门店数", "家"),
    "volume": ("总销量", "杯"),
    "net_profit": ("净利润", "人民币元"),
    "avg_gmv": ("单店月均GMV", "人民币元/店/月"),
    "same_store_growth": ("同店GMV同比增长率", "%"),
}


def quote_identifier(name):
    """列名来自 CSV 表头；双引号按 SQLite 标识符规则转义。"""
    return '"' + name.replace('"', '""') + '"'


def storage_mode():
    mode = app.config["DATA_STORAGE"]
    if mode not in ("mysql", "sqlite"):
        raise DataSyncError("database_config_error", "DATA_STORAGE 须为 mysql 或 sqlite。", 503)
    return mode


def file_signature(stat):
    return (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)


def database_signature():
    try:
        return file_signature(os.stat(DB_PATH))
    except OSError:
        return None


def source_stat():
    try:
        return os.stat(DATA_PATH)
    except OSError as error:
        raise DataSyncError("source_unavailable", "找不到或无法读取 CSV，保留上次有效数据，请检查源文件。", 503) from error


def source_metadata(version, row_count, stable_stat):
    return {
        "version": version,
        "row_count": row_count,
        "updated_at": datetime.fromtimestamp(stable_stat.st_mtime_ns / 1_000_000_000, timezone.utc).isoformat(),
    }


def read_stable_source(initial_stat):
    """读取一个稳定快照；保存过程中的截断或替换不能进入事务。"""
    try:
        with open(DATA_PATH, "rb") as file:
            opened = os.fstat(file.fileno())
            content = file.read()
            finished = os.fstat(file.fileno())
        # 改动时才短暂复核；未变更的轮询会直接走缓存。
        time.sleep(0.03)
        final_stat = os.stat(DATA_PATH)
    except OSError as error:
        raise DataSyncError("source_unavailable", "暂时无法读取 CSV，保留上次有效数据，请检查文件后重试。", 503) from error
    signatures = {file_signature(item) for item in (initial_stat, opened, finished, final_stat)}
    if len(signatures) != 1 or len(content) != final_stat.st_size:
        raise DataSyncError("csv_changing", "CSV 正在保存，保留上次有效数据，稍后自动重试。", 503)
    return content, final_stat


def validate_csv(content):
    """在触碰数据库前验证全部行；空白、缺列和坏数值不能产生部分导入。"""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise DataSyncError("csv_invalid", "CSV 必须使用 UTF-8 编码，原数据库数据未改变。") from error
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        headers = next(reader, None)
        if not headers or len(headers) != len(CSV_COLUMNS) or set(headers) != set(CSV_COLUMNS):
            raise DataSyncError("csv_invalid", "CSV 表头必须保留原来的 27 个字段，字段可重排，但不可缺失、增加或重复。")
        seen_ids = set()
        rows = []
        for row_number, values in enumerate(reader, start=2):
            if len(values) != len(headers):
                raise DataSyncError("csv_invalid", f"CSV 第 {row_number} 行列数不完整，原数据库数据未改变。")
            row = dict(zip(headers, (None if value == "" else value for value in values)))
            record_id = row["记录ID"]
            if not record_id or not record_id.strip() or record_id.strip() in seen_ids:
                raise DataSyncError("csv_invalid", f"CSV 第 {row_number} 行记录ID为空或重复，原数据库数据未改变。")
            seen_ids.add(record_id.strip())
            try:
                row["年份"] = int(row["年份"])
                if not 1 <= row["年份"] <= 9999:
                    raise ValueError("年份超出范围")
                if row["季度"] is not None:
                    row["季度"] = int(row["季度"])
                    if row["季度"] not in (1, 2, 3, 4):
                        raise ValueError("季度须为1至4")
                if row["数值"] is not None:
                    row["数值"] = float(row["数值"])
                    if not math.isfinite(row["数值"]):
                        raise ValueError("数值必须有限")
            except (TypeError, ValueError, OverflowError) as error:
                raise DataSyncError("csv_invalid", f"CSV 第 {row_number} 行年份、季度或数值不合法，原数据库数据未改变。") from error

            try:
                start_text, end_text = row["期间开始"], row["期间结束"]
                start = date.fromisoformat(start_text) if start_text else None
                end = date.fromisoformat(end_text) if end_text else None
                # 活动、累计等特殊披露允许只知道一端；标准季度和年度在下方严格校验。
                if start and end and start > end:
                    raise ValueError("期间日期顺序错误")
                if (start and start.isoformat() != start_text) or (end and end.isoformat() != end_text):
                    raise ValueError("日期须为YYYY-MM-DD")
                if row["期间类型"] == "季度":
                    quarter = row["季度"]
                    if quarter is None:
                        raise ValueError("季度记录必须填写季度")
                    month = quarter * 3
                    expected_start = date(row["年份"], month - 2, 1)
                    expected_end = date(row["年份"], month, calendar.monthrange(row["年份"], month)[1])
                    if start != expected_start or end != expected_end:
                        raise ValueError("季度和日期不一致")
                elif row["期间类型"] == "年度":
                    if row["季度"] is not None or start != date(row["年份"], 1, 1) or end != date(row["年份"], 12, 31):
                        raise ValueError("年度和日期不一致")
            except (TypeError, ValueError) as error:
                raise DataSyncError("csv_invalid", f"CSV 第 {row_number} 行期间日期与年份、季度不一致，原数据库数据未改变。") from error
            rows.append(tuple(row[column] for column in CSV_COLUMNS))
    except csv.Error as error:
        raise DataSyncError("csv_invalid", "CSV 内容尚未完整保存或引号格式不正确，原数据库数据未改变。") from error
    if not rows:
        raise DataSyncError("csv_invalid", "CSV 没有数据行，保留上次有效数据，请保存完整文件后重试。")
    return rows


def write_snapshot(rows):
    """同一事务内新增、更新及移除已从源删除的ID；不改其他表。"""
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5)
    except sqlite3.Error as error:
        raise DataSyncError("database_unavailable", "暂时无法打开数据库，稍后自动重试。", 503) from error
    try:
        conn.execute("BEGIN IMMEDIATE")
        schema = conn.execute("PRAGMA table_info(sales_data)").fetchall()
        if schema:
            names = {item[1] for item in schema}
            types_valid = all(item[2].upper() == COLUMN_TYPES.get(item[1], "TEXT") for item in schema)
            key_valid = any(item[1] == "记录ID" and item[5] == 1 for item in schema)
            if names != set(CSV_COLUMNS) or not types_valid or not key_valid:
                raise DataSyncError("database_schema_error", "现有 sales_data 表结构与原来的 27 个字段不一致，已保留数据库，请检查表结构。", 503)
        else:
            columns = ", ".join(
                f'{quote_identifier(name)} {COLUMN_TYPES.get(name, "TEXT")}'
                + (" PRIMARY KEY" if name == "记录ID" else "") for name in CSV_COLUMNS
            )
            conn.execute(f"CREATE TABLE sales_data ({columns})")
        names_sql = ", ".join(map(quote_identifier, CSV_COLUMNS))
        update_columns = [name for name in CSV_COLUMNS if name != "记录ID"]
        updates = ", ".join(f"{quote_identifier(name)} = excluded.{quote_identifier(name)}" for name in update_columns)
        changed = " OR ".join(f"sales_data.{quote_identifier(name)} IS NOT excluded.{quote_identifier(name)}" for name in update_columns)
        placeholders = ", ".join("?" for _ in CSV_COLUMNS)
        conn.executemany(
            f"INSERT INTO sales_data ({names_sql}) VALUES ({placeholders}) "
            f'ON CONFLICT("记录ID") DO UPDATE SET {updates} WHERE {changed}', rows,
        )
        conn.execute("CREATE TEMP TABLE csv_source_ids (id TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO csv_source_ids (id) VALUES (?)", ((row[0],) for row in rows))
        conn.execute('DELETE FROM sales_data WHERE NOT EXISTS (SELECT 1 FROM csv_source_ids WHERE csv_source_ids.id = sales_data."记录ID")')
        conn.commit()
    except DataSyncError:
        conn.rollback()
        raise
    except sqlite3.Error as error:
        conn.rollback()
        raise DataSyncError("database_unavailable", "数据库同步未完成，已回滚并保留上次有效数据，稍后自动重试。", 503) from error
    finally:
        conn.close()


def sync_sqlite_csv():
    with _SYNC_LOCK:
        key = (os.path.realpath(DATA_PATH), os.path.realpath(DB_PATH))
        initial_stat = source_stat()
        signature = file_signature(initial_stat)
        db_signature = database_signature()
        cached = _SYNC_CACHE.get(key)
        if cached and signature == cached["signature"] and db_signature == cached["database_signature"]:
            return dict(cached["metadata"])
        content, stable_stat = read_stable_source(initial_stat)
        version = hashlib.sha256(content).hexdigest()
        if cached and version == cached["metadata"]["version"] and db_signature == cached["database_signature"]:
            row_count = cached["metadata"]["row_count"]
        else:
            rows = validate_csv(content)
            write_snapshot(rows)
            row_count = len(rows)
        metadata = source_metadata(version, row_count, stable_stat)
        _SYNC_CACHE[key] = {
            "signature": file_signature(stable_stat),
            "database_signature": database_signature(), "metadata": metadata,
        }
        return dict(metadata)


def mysql_snapshot(include_records=False):
    with mysql_storage.snapshot_session() as (conn, cursor):
        content, stable_stat = read_stable_source(source_stat())
        version = hashlib.sha256(content).hexdigest()
        saved = mysql_storage.read_version(cursor)
        if saved and saved["source_hash"] == version:
            row_count = saved["row_count"]
        else:
            rows = validate_csv(content)
            mysql_storage.write_snapshot(conn, cursor, CSV_COLUMNS, rows, version)
            row_count = len(rows)
        records = mysql_storage.read_records(cursor) if include_records else None
    return source_metadata(version, row_count, stable_stat), records


def sync_csv():
    """CSV 是唯一数据源；原子同步成功后才公布新版本。"""
    return mysql_snapshot()[0] if storage_mode() == "mysql" else sync_sqlite_csv()


def import_csv(verbose=True):
    """保留原来的导入入口；现在同时支持新增、修改和删除。"""
    metadata = sync_csv()
    if verbose:
        print(f"数据库中共有 {metadata['row_count']} 条记录")
    return metadata["row_count"]


def read_database_records():
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in conn.execute('SELECT * FROM sales_data ORDER BY "记录ID"')]
        finally:
            conn.close()
    except sqlite3.Error as error:
        raise DataSyncError("database_unavailable", "暂时无法读取数据库，稍后自动重试。", 503) from error


def load_dashboard_data(mode):
    if mode == "mysql":
        return mysql_snapshot(include_records=True)
    with _SYNC_LOCK:
        return sync_sqlite_csv(), read_database_records()


def load_records():
    return load_dashboard_data(storage_mode())[1]


def build_periods(rows):
    periods = {}
    for row in rows:
        kind = row["期间类型"]
        if kind not in ("季度", "年度"):
            continue
        year = int(row["年份"])
        quarter = int(row["季度"]) if kind == "季度" else None
        value = f"{year}-Q{quarter}" if quarter else str(year)
        periods[value] = {
            "value": value,
            "label": f"{year} 年 Q{quarter}" if quarter else f"{year} 年度",
            "type": kind,
            "year": year,
            "quarter": quarter,
            "start": row["期间开始"],
            "end": row["期间结束"],
        }
    return sorted(
        periods.values(), key=lambda item: (item["end"], item["type"] == "季度"), reverse=True
    )


def build_metric_index(rows):
    # 只取汇总记录，避免把产品、城市级别等子集混入总量。
    index = {}
    for row in rows:
        if row["细分维度"] == "汇总" and row["细分对象"] == "全部":
            key = tuple(row[name] for name in (
                "期间类型", "期间开始", "期间结束", "地区", "经营模式", "指标"
            ))
            index[key] = row
    return index


def metric_row(index, period, region, mode, metric):
    name = METRICS[metric][0]
    if metric == "revenue":
        name = {"全部": "营业收入", "加盟": "加盟业务收入", "直营": "直营门店收入"}.get(mode, name)
    if metric == "stores":
        key = ("时点", period["end"], period["end"], region, mode, name)
    else:
        key = (period["type"], period["start"], period["end"], region, mode, name)
    row = index.get(key)
    # 只接受明确披露、同期间同范围的总销量；单品、均值、活动及跨年累计不会命中。
    if metric == "volume" and row and row["单位"] != "杯":
        return None
    return row


def numeric_value(row):
    if not row or row["数值"] is None or row["数据状态"] == "原文疑点待核":
        return None
    value = float(row["数值"])
    if not math.isfinite(value):
        return None
    return int(value) if value.is_integer() else value


def previous_year_period(period, period_map):
    year = period["year"] - 1
    key = f"{year}-Q{period['quarter']}" if period["quarter"] else str(year)
    return period_map.get(key)


def build_summary(index, period, period_map, region, mode):
    summary = {}
    previous = previous_year_period(period, period_map)
    for metric, (label, unit) in METRICS.items():
        row = metric_row(index, period, region, mode, metric)
        value = numeric_value(row)
        baseline = numeric_value(metric_row(index, previous, region, mode, metric)) if previous else None
        yoy = None
        # 基期为零或负数不展示容易误导的增长百分比；比率自身也不再计算同比百分比。
        if metric != "same_store_growth" and value is not None and baseline is not None and baseline > 0:
            yoy = round((value / baseline - 1) * 100, 2)
        note = "该期间、地区和经营模式下未披露；缺失值不代表零。"
        if metric == "volume" and not row:
            note = "原始数据未披露对应季度或年度的全品牌总销量。产品跨年累计销量和单店月均销量不等于总销量。"
        elif row:
            note = row["备注"] or note
        summary[metric] = {
            "label": row["指标"] if row else label,
            "value": value,
            "unit": row["单位"] if row else unit,
            "yoy": yoy,
            "record_id": row["记录ID"] if row else None,
            "status": row["数据状态"] if row else "未披露",
            "note": note,
        }
    return summary


def in_period(row, period):
    if row["期间类型"] == "时点":
        return row["期间结束"] == period["end"]
    return (
        row["期间类型"] == period["type"]
        and row["期间开始"] == period["start"]
        and row["期间结束"] == period["end"]
    )


def serialize_record(row):
    fields = {
        "id": "记录ID", "brand": "品牌", "data_range": "数据范围", "year": "年份", "quarter": "季度",
        "period_type": "期间类型", "period_start": "期间开始", "period_end": "期间结束",
        "region": "地区", "mode": "经营模式", "dimension": "细分维度", "segment": "细分对象",
        "metric": "指标", "nature": "统计性质", "unit": "单位", "status": "数据状态",
        "value_relation": "数值关系", "audit": "审计及披露性质", "formula": "计算公式",
        "source_title": "来源标题", "source_url": "来源网址", "source_date": "来源发布日期",
        "source_location": "来源定位", "retrieved_at": "检索日期", "original_suspect_value": "原文疑点值", "note": "备注",
    }
    result = {name: row[column] for name, column in fields.items()}
    result["value"] = numeric_value(row)
    return result


def filter_values(rows, column, preferred):
    values = {row[column] for row in rows if row[column]}
    return [value for value in preferred if value in values] + sorted(values.difference(preferred))


def complete_regional_periods(index, periods):
    return [
        item for item in periods if item["type"] == "季度" and all(
            numeric_value(metric_row(index, item, name, "全部", "stores")) is not None
            and numeric_value(metric_row(index, item, name, "全部", "avg_gmv")) is not None
            for name in CHINA_REGIONS
        )
    ]


def default_dashboard_period(rows, periods):
    complete_periods = complete_regional_periods(build_metric_index(rows), periods)
    return next(iter(complete_periods or periods), None)


def dashboard_payload(rows, periods, period, region, mode, records_scope="selected"):
    index = build_metric_index(rows)
    period_map = {item["value"]: item for item in periods}
    summary = build_summary(index, period, period_map, region, mode)
    trend_points = []
    has_trend_data = False
    for item in reversed(periods):
        if item["type"] != period["type"] or item["end"] > period["end"]:
            continue
        point = {"period": item["value"], "label": item["label"]}
        for metric in ("revenue", "gmv", "net_profit", "stores"):
            point[metric] = numeric_value(metric_row(index, item, region, mode, metric))
        trend_points.append(point)
        if any(point[key] is not None for key in ("revenue", "gmv", "net_profit", "stores")):
            has_trend_data = True
    # 保留中间未披露期间的 null，避免稀疏披露在图上被误连；全系列无数据仍为空态。
    if not has_trend_data:
        trend_points = []

    # 全国地区比较只受期间和经营模式影响；所选地区可在地图中高亮。
    regions = []
    for name in CHINA_REGIONS:
        regions.append({
            "region": name,
            "name": name,
            "stores": numeric_value(metric_row(index, period, name, mode, "stores")),
            "avg_gmv": numeric_value(metric_row(index, period, name, mode, "avg_gmv")),
            "same_store_growth": numeric_value(metric_row(index, period, name, mode, "same_store_growth")),
        })

    gmv_breakdown = []
    if region == "全球":
        for name in ("大中华区", "海外"):
            value = numeric_value(metric_row(index, period, name, mode, "gmv"))
            if value is not None:
                gmv_breakdown.append({"region": name, "name": name, "value": value, "share": None})
        # 只有两个互斥分区均有披露且与全球总额核对一致时才展示占比。
        total = summary["gmv"]["value"]
        if len(gmv_breakdown) == 2 and total and math.isclose(sum(item["value"] for item in gmv_breakdown), total, rel_tol=0.0001):
            for item in gmv_breakdown:
                item["share"] = round(item["value"] / total * 100, 2)

    revenue_breakdown = []
    if region == "全球":
        for business_mode in ("加盟", "直营"):
            if mode not in ("全部", business_mode):
                continue
            row = metric_row(index, period, region, business_mode, "revenue")
            value = numeric_value(row)
            if value is not None:
                revenue_breakdown.append({"name": row["指标"], "mode": business_mode, "value": value})

    selected_rows = [row for row in rows if in_period(row, period) and row["地区"] == region
                     and (mode == "全部" or row["经营模式"] == mode)]
    displayed_rows = rows if records_scope == "all" else selected_rows
    region_order = filter_values(rows, "地区", ["全球", "大中华区", "海外", *CHINA_REGIONS])
    mode_order = filter_values(rows, "经营模式", MODES)
    regional_periods = complete_regional_periods(index, periods)
    return {
        "filters": {
            "periods": periods,
            "regions": [{"value": name, "label": name} for name in region_order],
            "modes": [{"value": name, "label": name if name != "全部" else "全部经营模式"} for name in mode_order],
            "selected": {"period": period["value"], "region": region, "mode": mode},
        },
        "summary": summary,
        "trend": {
            "period_type": period["type"], "unit": "人民币元", "points": trend_points,
            "note": "仅展示截至所选期间的同粒度披露；金额单位为人民币元，门店数单位为家；空值不补零、不跨期回填。",
        },
        "regions": regions,
        "gmv_breakdown": gmv_breakdown,
        "revenue_breakdown": revenue_breakdown,
        "records": [serialize_record(row) for row in displayed_rows],
        "notes": [
            "总览指标严格使用所选期间、地区、经营模式的对应披露，不累加全球与区域、全部与加盟直营。",
            "季度、年度、半年度及前三季度口径独立；当前总览只采用所选季度或年度，门店数取同一末日的时点记录。",
            "GMV为订单折扣前、含相关增值税的门店销售额，不等于公司营业收入或消费者实际支付额。",
            "总销量仅采用同期间、同地区、同经营模式、单位为杯的明确汇总披露；未披露显示为空，产品、活动及跨年累计杯量不能替代。",
            "单店月均GMV为按足月营业门店月数加权的平均值，不能相加，也不能用期末门店数倒算总额。",
            "地图按公司披露的五个中国地区分组（含香港）比较，同期缺失值不回退到其他期间；地区筛选仅高亮地图，期间与经营模式筛选会重算地图。",
            "西南含云南、广西、贵州、四川、重庆；华东含浙江、安徽、江苏、江西、上海；中部含山东、山西、河南、陕西、湖北、湖南；华南含广东、海南、福建；中国其他地区为其余公司分类地区，含香港。",
            "同比仅比较上一年相同季度或相同年度；基期为零、负数或缺失时不展示增长百分比。",
        ],
        "meta": {
            "row_count": len(rows), "matched_count": len(selected_rows),
            "record_scope": records_scope, "records_count": len(displayed_rows),
            "latest_period": periods[0]["value"],
            "region_latest_period": regional_periods[0]["value"] if regional_periods else None,
            "selected_period_label": period["label"],
            "region_comparison_scope": "公司中国地区分组（含香港）；同期间、同经营模式的全国比较，所选地区仅作高亮。",
            "source_file": "data/bawangchaji.csv",
        },
    }


@app.route("/api/dashboard")
def dashboard():
    storage = storage_mode()
    source, rows = load_dashboard_data(storage)
    periods = build_periods(rows)
    if not periods:
        return jsonify({"error": {"code": "no_data", "message": "数据库中没有可用的季度或年度记录"}}), 503
    default_period = default_dashboard_period(rows, periods)
    period_key = request.args.get("period", default_period["value"])
    available_regions = filter_values(rows, "地区", ["全球", "大中华区", "海外", *CHINA_REGIONS])
    available_modes = filter_values(rows, "经营模式", MODES)
    if not available_regions or not available_modes:
        return jsonify({"error": {"code": "no_data", "message": "CSV 中没有可用的地区或经营模式"}}), 503
    region = request.args.get("region", available_regions[0])
    mode = request.args.get("mode", available_modes[0])
    records_scope = request.args.get("record_scope", "selected")
    period = next((item for item in periods if item["value"] == period_key), None)
    invalid_field = "period" if period is None else "region" if region not in available_regions else "mode" if mode not in available_modes else "record_scope" if records_scope not in ("selected", "all") else None
    if invalid_field:
        return jsonify({"error": {
            "code": "invalid_filter", "field": invalid_field,
            "message": f"无效的筛选参数：{invalid_field}，请使用筛选列表中的值。",
        }}), 400
    payload = dashboard_payload(rows, periods, period, region, mode, records_scope=records_scope)
    payload["meta"].update(data_version=source["version"], source_updated_at=source["updated_at"], storage=storage)
    return jsonify(payload)


@app.route("/api/data-version")
def data_version():
    return jsonify(sync_csv())


@app.route("/api/orders")
def order_dashboard():
    requested_year = request.args.get("year", str(orders.YEARS[-1]))
    year = next((candidate for candidate in orders.YEARS if str(candidate) == requested_year), None)
    city = request.args.get("city", "")
    invalid_field = "year" if year is None else "city" if city and city not in orders.CITIES else None
    if invalid_field:
        return jsonify({"error": {
            "code": "invalid_filter", "field": invalid_field,
            "message": f"无效的筛选参数：{invalid_field}，请使用筛选列表中的值。",
        }}), 400

    storage = storage_mode()
    try:
        if storage == "mysql":
            with mysql_storage.connect_mysql() as conn:
                payload = orders.mysql_summary(conn, year, city)
        else:
            with closing(sqlite3.connect(DB_PATH, timeout=5)) as conn:
                payload = orders.sqlite_summary(conn, year, city)
    except (sqlite3.Error, TimeoutError) as error:
        raise DataSyncError("database_unavailable", "暂时无法读取模拟订单，稍后自动重试。", 503) from error
    payload["meta"] = {"storage": storage}
    return jsonify(payload)


@app.errorhandler(DataSyncError)
def data_sync_error(error):
    return jsonify({"error": {"code": error.code, "message": error.message}}), error.status


@app.after_request
def disable_api_cache(response):
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


def run():
    try:
        import_csv()
    except DataSyncError as error:
        app.logger.warning(error.message)
    app.run(host=os.environ.get("APP_HOST", "127.0.0.1"), port=int(os.environ.get("APP_PORT", "8080")))


if __name__ == "__main__":
    run()
