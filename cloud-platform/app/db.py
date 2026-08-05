# -*- coding: utf-8 -*-
"""数据库引擎、会话与 SQLite 增量迁移。"""
import os

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./asset_tracker.db")
_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
# PostgreSQL 并发连接池调优：避免高并发/WS 长连接时连接耗尽（默认池仅 5）。
_engine_kwargs = {"connect_args": _connect_args, "pool_pre_ping": True}
if not DATABASE_URL.startswith("sqlite"):
    _engine_kwargs.update(pool_size=10, max_overflow=20, pool_recycle=1800)
engine = create_engine(DATABASE_URL, **_engine_kwargs)

if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


def _add_columns(conn, table, additions):
    inspector = inspect(conn)
    if table not in set(inspector.get_table_names()):
        return
    columns = {column["name"] for column in inspector.get_columns(table)}
    for name, ddl in additions.items():
        if name not in columns:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def _migrate_telemetry_event_index(conn):
    """将旧版 event_id 全局唯一约束迁移为设备内唯一。"""
    table_sql = conn.execute(text("SELECT sql FROM sqlite_master WHERE type='table' AND name='telemetry'")).scalar() or ""
    compact = "".join(table_sql.lower().split())
    if "unique(event_id)" not in compact:
        conn.execute(text("DROP INDEX IF EXISTS uq_telemetry_event_id"))
        return
    conn.execute(text("ALTER TABLE telemetry RENAME TO telemetry_legacy_event_index"))
    conn.execute(text("""
        CREATE TABLE telemetry (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            event_id VARCHAR(128), device_id VARCHAR(64), shipment_id VARCHAR(64), ts INTEGER,
            lat FLOAT, lon FLOAT, accuracy FLOAT, source VARCHAR(32), temp FLOAT,
            humidity FLOAT, pressure FLOAT, ax FLOAT, ay FLOAT, az FLOAT,
            motion_state VARCHAR(16), motion_conf FLOAT, battery_pct FLOAT,
            battery_voltage FLOAT, charging BOOLEAN, estimated_runtime_hours FLOAT,
            created_at VARCHAR(40),
            FOREIGN KEY(device_id) REFERENCES devices(id),
            FOREIGN KEY(shipment_id) REFERENCES shipments(id),
            CONSTRAINT uq_telemetry_device_event_id UNIQUE (device_id, event_id)
        )
    """))
    columns = "id,event_id,device_id,shipment_id,ts,lat,lon,accuracy,source,temp,humidity,pressure,ax,ay,az,motion_state,motion_conf,battery_pct,battery_voltage,charging,estimated_runtime_hours,created_at"
    conn.execute(text(f"INSERT INTO telemetry ({columns}) SELECT {columns} FROM telemetry_legacy_event_index"))
    conn.execute(text("DROP TABLE telemetry_legacy_event_index"))


def _migrate_sqlite():
    """为已有演示数据库补齐新增列和索引；可重复安全执行。"""
    if not DATABASE_URL.startswith("sqlite"):
        return
    with engine.begin() as conn:
        _add_columns(conn, "devices", {
            "last_seen_at": "INTEGER",
            "tenant_id": "INTEGER",
            "status": "VARCHAR(32) NOT NULL DEFAULT 'active'",
            "config_version": "INTEGER NOT NULL DEFAULT 1",
            "applied_config_version": "INTEGER NOT NULL DEFAULT 0",
            "last_battery_pct": "FLOAT",
            "estimated_runtime_hours": "FLOAT",
        })
        _add_columns(conn, "telemetry", {
            "event_id": "VARCHAR(128)",
            "shipment_id": "VARCHAR(64)",
            "battery_pct": "FLOAT",
            "battery_voltage": "FLOAT",
            "charging": "BOOLEAN",
            "estimated_runtime_hours": "FLOAT",
        })
        _add_columns(conn, "alerts", {
            "shipment_id": "VARCHAR(64)",
            "active_key": "VARCHAR(128)",
            "active": "BOOLEAN NOT NULL DEFAULT 0",
            "opened_ts": "INTEGER",
            "last_seen_ts": "INTEGER",
            "resolved_ts": "INTEGER",
            "occurrences": "INTEGER NOT NULL DEFAULT 1",
        })
        _add_columns(conn, "geofences", {
            "fence_type": "VARCHAR(24) NOT NULL DEFAULT 'circle'",
            "trigger_mode": "VARCHAR(24) NOT NULL DEFAULT 'both'",
            "dwell_timeout_seconds": "INTEGER NOT NULL DEFAULT 0",
            "enabled": "BOOLEAN NOT NULL DEFAULT 1",
        })
        tables = set(inspect(conn).get_table_names())
        if "telemetry" in tables:
            _migrate_telemetry_event_index(conn)
        tables = set(inspect(conn).get_table_names())
        if "alerts" in tables:
            conn.execute(text("UPDATE alerts SET opened_ts=ts WHERE opened_ts IS NULL"))
            conn.execute(text("UPDATE alerts SET last_seen_ts=ts WHERE last_seen_ts IS NULL"))
        indexes = [
            "CREATE INDEX IF NOT EXISTS ix_devices_last_seen_at ON devices(last_seen_at)",
            "CREATE INDEX IF NOT EXISTS ix_devices_tenant_id ON devices(tenant_id)",
            "CREATE INDEX IF NOT EXISTS ix_telemetry_device_ts ON telemetry(device_id, ts)",
            "CREATE INDEX IF NOT EXISTS ix_telemetry_shipment_id ON telemetry(shipment_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_telemetry_device_event_id ON telemetry(device_id, event_id) WHERE event_id IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS ix_alerts_active_key ON alerts(active_key)",
            "CREATE INDEX IF NOT EXISTS ix_alerts_shipment_id ON alerts(shipment_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_binding_active_device ON shipment_device_bindings(device_id) WHERE active = 1",
        ]
        if "telemetry" in tables:
            conn.execute(text("DROP INDEX IF EXISTS uq_telemetry_event_id"))
        for ddl in indexes:
            table = ddl.split(" ON ", 1)[1].split("(", 1)[0]
            if table in tables:
                conn.execute(text(ddl))


def init_db():
    import models  # noqa: F401  确保所有表已注册
    Base.metadata.create_all(bind=engine)
    _migrate_sqlite()
