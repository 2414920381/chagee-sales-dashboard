"""MySQL 8.4 snapshot storage for the public disclosure dataset."""

import hashlib
import os
from contextlib import contextmanager

import pymysql
from pymysql.constants import ER
from pymysql.cursors import DictCursor


class DataSyncError(Exception):
    def __init__(self, code, message, status=422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


ID_COLUMN = "记录ID"
ID_MAX_LENGTH = 768
COLUMN_TYPES = {
    ID_COLUMN: f"varchar({ID_MAX_LENGTH})",
    "年份": "smallint unsigned",
    "季度": "tinyint unsigned",
    "数值": "double",
}


def quote(name):
    return "`" + name.replace("`", "``") + "`"


@contextmanager
def connect_mysql():
    database = os.environ.get("MYSQL_DATABASE", "bawangchaji")
    try:
        port = int(os.environ.get("MYSQL_PORT", "3306"))
    except ValueError as error:
        raise DataSyncError("database_config_error", "MYSQL_PORT 应为整数端口。", 503) from error
    if not 1 <= port <= 65535:
        raise DataSyncError("database_config_error", "MYSQL_PORT 超出端口范围。", 503)

    try:
        with pymysql.connect(
            host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
            port=port,
            user=os.environ.get("MYSQL_USER", "chagee"),
            password=os.environ.get("MYSQL_PASSWORD", ""),
            database=database,
            unix_socket=os.environ.get("MYSQL_UNIX_SOCKET") or None,
            charset="utf8mb4",
            autocommit=True,
            sql_mode="STRICT_ALL_TABLES",
            cursorclass=DictCursor,
            connect_timeout=5,
            read_timeout=10,
            write_timeout=10,
        ) as conn:
            yield conn
    except pymysql.MySQLError as error:
        raise DataSyncError("database_unavailable", "暂时无法读取或同步 MySQL，稍后自动重试。", 503) from error


@contextmanager
def snapshot_session():
    """Serialize source reads and writes across processes sharing one database."""
    database = os.environ.get("MYSQL_DATABASE", "bawangchaji")
    lock_name = "chagee:" + hashlib.sha256(database.lower().encode()).hexdigest()[:56]
    with connect_mysql() as conn, conn.cursor() as cursor:
        cursor.execute("SELECT GET_LOCK(%s, 5) AS acquired", (lock_name,))
        if cursor.fetchone()["acquired"] != 1:
            raise DataSyncError("database_busy", "数据库正在同步，稍后自动重试。", 503)
        # Closing the connection releases both the lock and any unfinished transaction.
        yield conn, cursor


def read_version(cursor):
    try:
        cursor.execute(
            "SELECT source_hash, row_count FROM dashboard_sync_state WHERE id = 1 AND EXISTS "
            "(SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'sales_data')"
        )
        return cursor.fetchone()
    except pymysql.ProgrammingError as error:
        if error.args[0] != ER.NO_SUCH_TABLE:
            raise
        return None


def read_records(cursor):
    cursor.execute("SELECT * FROM sales_data ORDER BY " + quote(ID_COLUMN))
    return list(cursor.fetchall())


def prepare_tables(cursor, columns):
    types = {name: COLUMN_TYPES.get(name, "longtext") for name in columns}
    definitions = ", ".join(f"{quote(name)} {kind}" for name, kind in types.items())
    cursor.execute(
        f"CREATE TABLE IF NOT EXISTS sales_data ({definitions}, PRIMARY KEY ({quote(ID_COLUMN)})) "
        "ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin"
    )
    cursor.execute("SHOW FULL COLUMNS FROM sales_data")
    fields = cursor.fetchall()
    actual_types = {field["Field"]: field["Type"] for field in fields}
    primary_key = [field["Field"] for field in fields if field["Key"] == "PRI"]
    id_collation = next((field["Collation"] for field in fields if field["Field"] == ID_COLUMN), None)
    cursor.execute(
        "SELECT ENGINE AS engine FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'sales_data'"
    )
    if (
        actual_types != types or primary_key != [ID_COLUMN]
        or id_collation != "utf8mb4_0900_bin" or cursor.fetchone()["engine"] != "InnoDB"
    ):
        raise DataSyncError(
            "database_schema_error", "现有 MySQL sales_data 表结构与项目定义不一致，已保留数据库，请检查表结构。", 503
        )
    cursor.execute(
        "CREATE TABLE IF NOT EXISTS dashboard_sync_state ("
        "id TINYINT UNSIGNED PRIMARY KEY, source_hash CHAR(64) NOT NULL, row_count INT UNSIGNED NOT NULL"
        ") ENGINE=InnoDB"
    )


def write_snapshot(conn, cursor, columns, rows, version):
    """Reconcile a validated snapshot and its version in one InnoDB transaction."""
    if any(len(row[0]) > ID_MAX_LENGTH for row in rows):
        raise DataSyncError("csv_invalid", f"MySQL 记录ID最多 {ID_MAX_LENGTH} 个字符，原数据库数据未改变。")

    # Permanent DDL commits implicitly in MySQL; only run it before the data transaction.
    prepare_tables(cursor, columns)
    cursor.execute("CREATE TEMPORARY TABLE dashboard_source LIKE sales_data")
    names = ", ".join(map(quote, columns))
    placeholders = ", ".join("%s" for _ in columns)
    cursor.executemany(f"INSERT INTO dashboard_source ({names}) VALUES ({placeholders})", rows)

    key = quote(ID_COLUMN)
    update_columns = [quote(name) for name in columns if name != ID_COLUMN]
    assignments = ", ".join(f"saved.{name} = source.{name}" for name in update_columns)
    unchanged = " AND ".join(f"saved.{name} <=> source.{name}" for name in update_columns)
    source_columns = ", ".join(f"source.{quote(name)}" for name in columns)
    conn.begin()
    cursor.execute(
        f"UPDATE sales_data AS saved JOIN dashboard_source AS source ON saved.{key} = source.{key} "
        f"SET {assignments} WHERE NOT ({unchanged})"
    )
    cursor.execute(
        f"INSERT INTO sales_data ({names}) SELECT {source_columns} FROM dashboard_source AS source "
        f"LEFT JOIN sales_data AS saved ON saved.{key} = source.{key} WHERE saved.{key} IS NULL"
    )
    cursor.execute(
        f"DELETE saved FROM sales_data AS saved LEFT JOIN dashboard_source AS source "
        f"ON source.{key} = saved.{key} WHERE source.{key} IS NULL"
    )
    cursor.execute(
        "REPLACE INTO dashboard_sync_state (id, source_hash, row_count) VALUES (1, %s, %s)", (version, len(rows))
    )
    conn.commit()
