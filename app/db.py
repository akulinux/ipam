from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings


DATABASE_URL = settings.database_url
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def normalize_reference_data(connection, table_names: set[str]) -> None:
    if "ip_assets" in table_names:
        connection.execute(
            text(
                "UPDATE ip_assets SET status = '闲置', is_unknown = TRUE "
                "WHERE status = '未知'"
            )
        )

    device_type_map = {
        "物理服务器": "服务器",
        "个人PC": "电脑",
        "存储设备": "存储",
        "网络设备": "交换机",
    }
    for table in ("devices", "ip_assets"):
        if table not in table_names:
            continue
        for old_value, new_value in device_type_map.items():
            connection.execute(
                text(
                    f"UPDATE {table} SET device_type = :new_value "
                    "WHERE device_type = :old_value"
                ),
                {"old_value": old_value, "new_value": new_value},
            )

    if "alerts" in table_names:
        connection.execute(
            text(
                "UPDATE alerts SET title = :title "
                "WHERE alert_type = 'unknown_ip' AND title <> :title"
            ),
            {"title": "发现待确认 IP"},
        )
        connection.execute(
            text(
                "UPDATE alerts SET description = :description "
                "WHERE alert_type = 'unknown_ip' "
                "AND (description LIKE :old_register_text "
                "OR description LIKE :old_unknown_text)"
            ),
            {
                "description": "扫描发现该 IP 尚未人工维护资产信息，请核验后补全。",
                "old_register_text": "%未在资产库登记%",
                "old_unknown_text": "%陌生%接入%",
            },
        )


def ensure_schema() -> None:
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())

    table_additions = {
        "devices": {"extra_data": "JSON"},
        "network_interfaces": {"extra_data": "JSON"},
        "ip_assets": {
            "device_type": "VARCHAR(80) DEFAULT ''",
            "location": "VARCHAR(160) DEFAULT ''",
            "purpose": "VARCHAR(160) DEFAULT ''",
            "owner": "VARCHAR(80) DEFAULT ''",
            "extra_data": "JSON",
        },
    }
    pending: dict[str, dict[str, str]] = {}
    for table, additions in table_additions.items():
        if table not in table_names:
            continue
        existing_columns = {
            column["name"] for column in inspector.get_columns(table)
        }
        missing = {
            name: definition
            for name, definition in additions.items()
            if name not in existing_columns
        }
        if missing:
            pending[table] = missing

    with engine.begin() as connection:
        for table, additions in pending.items():
            for name, definition in additions.items():
                connection.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                )
        normalize_reference_data(connection, table_names)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
