"""Seeded synthetic orders for the tutorial charts, separate from public disclosures."""

from datetime import date, timedelta
from random import Random


YEARS = (2024, 2025)
CITIES = ("北京", "上海", "广州", "深圳", "成都", "杭州", "武汉", "南京", "西安", "重庆", "长沙", "苏州", "郑州", "天津", "青岛")
PRODUCTS = (
    ("伯牙绝弦", "原叶鲜奶茶", 1700),
    ("茉莉雪芽", "原叶鲜奶茶", 1800),
    ("桂花弄", "原叶鲜奶茶", 1900),
    ("鸭屎香柠檬茶", "柠檬茶", 1700),
    ("芝芝葡萄", "鲜果茶", 2100),
    ("桃桃乌龙", "鲜果茶", 1900),
    ("满杯橙意", "鲜果茶", 1900),
    ("青柑普洱", "现萃茶", 1500),
)
ORDERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS sample_orders (
    order_id INTEGER PRIMARY KEY,
    order_date VARCHAR(10) NOT NULL,
    city VARCHAR(12) NOT NULL,
    drink VARCHAR(24) NOT NULL,
    category VARCHAR(24) NOT NULL,
    cups INTEGER NOT NULL,
    list_cents INTEGER NOT NULL,
    paid_cents INTEGER NOT NULL,
    is_member INTEGER NOT NULL,
    season VARCHAR(2) NOT NULL,
    weather VARCHAR(4) NOT NULL,
    campaign VARCHAR(12) NOT NULL,
    day_type VARCHAR(8) NOT NULL,
    discount_band VARCHAR(12) NOT NULL
)
"""


def generate_orders():
    """One paid, single-SKU order per row. All prices and activity are synthetic."""
    random = Random(2708)
    end = date(YEARS[-1] + 1, 1, 1)
    day = date(YEARS[0], 1, 1)
    order_id = 0
    while day < end:
        weekday = day.isoweekday()
        season = ("冬季", "冬季", "春季", "春季", "春季", "夏季", "夏季", "夏季", "秋季", "秋季", "秋季", "冬季")[day.month - 1]
        holiday = (day.month, day.day) in {(1, 1), (5, 1), (5, 2), (5, 3), (10, 1), (10, 2), (10, 3)}
        day_type = "节假日样本" if holiday else "非节假日"
        campaign = "节日活动" if holiday else "会员日" if day.day == 18 else "无活动"
        for city_index, city in enumerate(CITIES):
            weather = random.choices(("晴", "多云", "雨"), (53, 30, 17))[0]
            activity = 2 + city_index % 4 + (season == "夏季") + (weekday >= 6) + (campaign != "无活动")
            for _ in range(random.randint(max(1, activity - 2), activity + 2)):
                drink, category, price = random.choices(PRODUCTS, (29, 16, 13, 12, 10, 8, 7, 5))[0]
                cups = random.choices((1, 2, 3, 4), (70, 20, 8, 2))[0]
                member = random.random() < (0.85 if campaign == "会员日" else 0.65)
                discount = random.choices((0, 10, 20, 30), (63, 24, 10, 3) if campaign == "无活动" else (18, 25, 39, 18))[0]
                gross = price * cups
                order_id += 1
                yield (order_id, day.isoformat(), city, drink, category, cups, gross, gross * (100 - discount) // 100,
                       int(member), season, weather, campaign, day_type, f"{10 - discount // 10}折" if discount else "原价")
        day += timedelta(days=1)


def initialize_orders(cursor, placeholder):
    cursor.execute("SELECT 1 FROM sample_orders LIMIT 1")
    if cursor.fetchone() is None:
        placeholders = ", ".join([placeholder] * 14)
        cursor.executemany(f"INSERT INTO sample_orders VALUES ({placeholders})", generate_orders())


# The SQL expressions are owned by the app. Only filter values are bound from requests.
GROUPS = {
    "monthly": ("SUBSTR(order_date, 1, 7)", "name"),
    "products": ("drink", "cups DESC, name"),
    "categories": ("category", "cups DESC, name"),
    "cities": ("city", "paid_cents DESC, name"),
    "seasons": ("season", "name"),
    "weather": ("weather", "name"),
    "campaigns": ("campaign", "name"),
    "day_types": ("day_type", "name"),
    "discounts": ("discount_band", "name"),
}
TOTALS = """
COUNT(*) AS orders, COALESCE(SUM(cups), 0) AS cups,
COALESCE(SUM(list_cents), 0) AS list_cents, COALESCE(SUM(paid_cents), 0) AS paid_cents,
COALESCE(SUM(is_member), 0) AS member_orders
"""


def summarize_orders(cursor, placeholder, year, city):
    checks = [f"order_date >= {placeholder}", f"order_date < {placeholder}"]
    params = [f"{year}-01-01", f"{year + 1}-01-01"]
    if city:
        checks.append(f"city = {placeholder}")
        params.append(city)
    population = f"FROM sample_orders WHERE {' AND '.join(checks)}"

    def fetch(query):
        cursor.execute(query, tuple(params))
        columns = [column[0] for column in cursor.description]
        rows = (dict(row) if hasattr(row, "keys") else dict(zip(columns, row)) for row in cursor.fetchall())
        # MySQL returns Decimal for integer sums; preserve whole fen and counts in JSON.
        return [{key: value if isinstance(value, str) else int(value) for key, value in row.items()} for row in rows]

    summary = fetch(f"SELECT {TOTALS} {population}")[0]
    views = {
        name: fetch(
            f"SELECT {group} AS name, COUNT(DISTINCT order_date) AS active_days, {TOTALS} "
            f"{population} GROUP BY {group} ORDER BY {sorting}"
        )
        for name, (group, sorting) in GROUPS.items()
    }
    heatmap = fetch(
        f"SELECT city, drink, SUM(cups) AS cups {population} GROUP BY city, drink ORDER BY city, drink"
    )
    return {"selected": {"year": year, "city": city}, "summary": summary, "views": views, "heatmap": heatmap,
            "filters": {"years": YEARS, "cities": CITIES}, "source": "synthetic"}


def sqlite_summary(connection, year, city):
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(ORDERS_SCHEMA)
        initialize_orders(connection.cursor(), "?")
    return summarize_orders(connection.cursor(), "?", year, city)


def mysql_summary(connection, year, city):
    with connection.cursor() as cursor:
        lock = "CONCAT('chagee:orders:', LEFT(SHA2(DATABASE(), 256), 32))"
        cursor.execute(f"SELECT GET_LOCK({lock}, 5) AS acquired")
        if cursor.fetchone()["acquired"] != 1:
            raise TimeoutError("Waiting for the synthetic order dataset")
        try:
            # MySQL commits CREATE TABLE implicitly. Begin the seed transaction after DDL.
            cursor.execute(ORDERS_SCHEMA + " ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4")
            connection.begin()
            initialize_orders(cursor, "%s")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.execute(f"SELECT RELEASE_LOCK({lock})")
        return summarize_orders(cursor, "%s", year, city)
