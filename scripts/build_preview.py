"""Build a static, read-only GitHub Pages copy of the dashboard."""

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from itertools import product
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import app as dashboard  # noqa: E402
from backend import orders  # noqa: E402


def build_snapshot(source):
    content = source.read_bytes()
    rows = [dict(zip(dashboard.CSV_COLUMNS, values)) for values in dashboard.validate_csv(content)]
    rows.sort(key=lambda row: row["记录ID"])
    periods = dashboard.build_periods(rows)
    regions = dashboard.filter_values(rows, "地区", ["全球", "大中华区", "海外", *dashboard.CHINA_REGIONS])
    modes = dashboard.filter_values(rows, "经营模式", dashboard.MODES)
    default_period = dashboard.default_dashboard_period(rows, periods)
    default_view = dashboard.dashboard_payload(rows, periods, default_period, regions[0], modes[0])
    views = {}
    for period, region, mode in product(periods, regions, modes):
        view = dashboard.dashboard_payload(rows, periods, period, region, mode)
        del view["filters"]
        del view["notes"]
        view["record_ids"] = [row["id"] for row in view.pop("records")]
        views["|".join((period["value"], region, mode))] = view
    return {
        "filters": default_view["filters"],
        "notes": default_view["notes"],
        "records": [dashboard.serialize_record(row) for row in rows],
        "views": views,
        "version": hashlib.sha256(content).hexdigest(),
        "published_at": datetime.now(timezone.utc).date().isoformat(),
    }


def build_preview(destination):
    if destination.exists() and any(destination.iterdir()):
        raise SystemExit("请指定空目录以构建静态预览。")
    snapshot = build_snapshot(ROOT / "data/bawangchaji.csv")
    shutil.copytree(ROOT / "frontend", destination, dirs_exist_ok=True)
    assets = destination / "assets"
    (assets / "disclosures.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")), encoding="utf-8",
    )
    connection = sqlite3.connect(":memory:")
    try:
        order_views = {
            f"{year}|{city}": orders.sqlite_summary(connection, year, city)
            for year, city in product(orders.YEARS, ("", *orders.CITIES))
        }
    finally:
        connection.close()
    (assets / "sample-orders.json").write_text(json.dumps(
        {"default_year": orders.YEARS[-1], "views": order_views}, ensure_ascii=False, separators=(",", ":"),
    ), encoding="utf-8")
    for page in ("index.html", "orders.html"):
        path = destination / page
        path.write_text(path.read_text(encoding="utf-8").replace(
            '<meta name="dashboard-runtime" content="api">',
            '<meta name="dashboard-runtime" content="snapshot">',
        ), encoding="utf-8")
    (destination / ".nojekyll").touch()
    print(f"已生成 {len(snapshot['records'])} 条披露记录的只读演示：{destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    build_preview(parser.parse_args().destination)
