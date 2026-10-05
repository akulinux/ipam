import argparse
import ipaddress
import sys
from contextlib import contextmanager
from pathlib import Path
from collections.abc import Generator

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from .db import SessionLocal, ensure_schema
from .main import (
    AssetCreate,
    AssetUpdate,
    DEVICE_TYPES,
    asset_ip_sort_value,
    asset_payload,
    create_workbook,
    ensure_asset_interface,
    find_asset_by_host,
    get_or_create_asset_network,
    normalize_asset_ip,
)
from .models import Alert, Device, IPAsset, Network, NetworkInterface, ScanJob
from .scanner import run_scan


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def print_table(rows: list[dict], columns: list[tuple[str, str]]) -> None:
    if not rows:
        print("没有数据")
        return

    widths = []
    for key, title in columns:
        values = [str(row.get(key, "")) for row in rows]
        widths.append(max(len(title), *(len(value) for value in values)))

    header = "  ".join(title.ljust(widths[index]) for index, (_, title) in enumerate(columns))
    print(header)
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print(
            "  ".join(
                str(row.get(key, "")).ljust(widths[index])
                for index, (key, _) in enumerate(columns)
            )
        )


def init_db(_args: argparse.Namespace) -> None:
    ensure_schema()
    print("数据库已初始化")


def clear_data(args: argparse.Namespace) -> None:
    ensure_schema()
    if not args.yes:
        raise SystemExit("清空数据需要增加 --yes 确认")
    with session_scope() as db:
        for model in (Alert, ScanJob, IPAsset, NetworkInterface, Device, Network):
            db.execute(delete(model))
        if db.bind and db.bind.dialect.name == "sqlite":
            has_sequence = db.execute(
                text(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'sqlite_sequence'"
                )
            ).scalar()
            if has_sequence:
                db.execute(
                    text(
                        "DELETE FROM sqlite_sequence WHERE name IN "
                        "('alerts','scan_jobs','ip_assets','network_interfaces','devices','networks')"
                    )
                )
    print("资产、网段、扫描、告警数据已清空")


def show_summary(_args: argparse.Namespace) -> None:
    ensure_schema()
    with session_scope() as db:
        networks = db.scalars(select(Network)).all()
        assets = db.scalars(select(IPAsset)).all()
        alerts = db.scalars(select(Alert).where(Alert.status == "open")).all()
        total_addresses = 0
        for network in networks:
            total_addresses += max(0, ipaddress.ip_network(network.cidr, strict=False).num_addresses - 2)
        used = sum(asset.status == "在用" for asset in assets)
        online = sum(asset.is_online for asset in assets)
        print(f"地址总量: {total_addresses}")
        print(f"资产数量: {len(assets)}")
        print(f"在用地址: {used}")
        print(f"在线资产: {online}")
        print(f"待确认IP: {sum(asset.is_unknown for asset in assets)}")
        print(f"冲突资产: {sum(asset.is_conflict for asset in assets)}")
        print(f"待处理告警: {len(alerts)}")


def list_assets(args: argparse.Namespace) -> None:
    ensure_schema()
    with session_scope() as db:
        rows = [asset_payload(asset) for asset in db.scalars(select(IPAsset).order_by(IPAsset.id)).all()]
        if args.status:
            rows = [row for row in rows if row["status"] == args.status]
        if args.search:
            query = args.search.lower()
            rows = [
                row
                for row in rows
                if query in " ".join(str(row.get(key, "")) for key in (
                    "ip_address",
                    "gateway",
                    "mac",
                    "vlan",
                    "device_type",
                    "location",
                    "purpose",
                    "owner",
                    "notes",
                )).lower()
            ]
        if args.sort in {"ip", "ip_address"}:
            rows.sort(key=asset_ip_sort_value)
        else:
            rows.sort(key=lambda row: int(row["sequence"] or 0))
        rows = rows[: args.limit]
        print_table(
            rows,
            [
                ("sequence", "序号"),
                ("ip_address", "IP地址"),
                ("status", "状态"),
                ("mask", "掩码"),
                ("gateway", "网关"),
                ("mac", "MAC"),
                ("vlan", "VLAN"),
                ("device_type", "设备类型"),
                ("owner", "责任人"),
            ],
        )


def add_asset(args: argparse.Namespace) -> None:
    ensure_schema()
    payload = AssetCreate(
        ip_address=args.ip,
        mask=args.mask,
        status=args.status,
        gateway=args.gateway,
        mac=args.mac,
        vlan=args.vlan,
        device_type=args.device_type,
        location=args.location,
        purpose=args.purpose,
        owner=args.owner,
        notes=args.notes,
    )
    with session_scope() as db:
        normalized, address, network_range = normalize_asset_ip(db, payload.ip_address, payload.mask)
        if find_asset_by_host(db, str(address)):
            raise SystemExit("该 IP 已存在")
        network = get_or_create_asset_network(db, network_range, payload.gateway, payload.vlan)
        asset = IPAsset(
            ip_cidr=normalized,
            status=payload.status,
            gateway=payload.gateway,
            mac=payload.mac,
            vlan=payload.vlan,
            device_type=payload.device_type,
            location=payload.location,
            purpose=payload.purpose,
            owner=payload.owner,
            notes=payload.notes,
            network_id=network.id,
            source="cli",
        )
        db.add(asset)
        db.flush()
        ensure_asset_interface(db, asset, str(address), payload.model_dump())
        print(f"已新增资产: {asset.ip_cidr}")


def update_asset(args: argparse.Namespace) -> None:
    ensure_schema()
    raw_changes = {
        "ip_address": args.ip,
        "mask": args.mask,
        "status": args.status,
        "gateway": args.gateway,
        "mac": args.mac,
        "vlan": args.vlan,
        "device_type": args.device_type,
        "location": args.location,
        "purpose": args.purpose,
        "owner": args.owner,
        "notes": args.notes,
    }
    changes = {key: value for key, value in raw_changes.items() if value is not None}
    AssetUpdate(**changes)
    with session_scope() as db:
        asset = db.get(IPAsset, args.asset_id)
        if asset is None:
            raise SystemExit("资产不存在")
        if ("ip_address" in changes and changes["ip_address"]) or ("mask" in changes and changes["mask"]):
            raw_ip = str(changes.get("ip_address") or asset.ip_cidr.split("/", 1)[0])
            normalized, address, network_range = normalize_asset_ip(db, raw_ip, str(changes.get("mask") or ""))
            if find_asset_by_host(db, str(address), exclude_id=asset.id):
                raise SystemExit("该 IP 已存在")
            asset.ip_cidr = normalized
            asset.network_id = get_or_create_asset_network(
                db,
                network_range,
                str(changes.get("gateway") or asset.gateway),
                str(changes.get("vlan") or asset.vlan),
            ).id

        for field in (
            "status",
            "gateway",
            "mac",
            "vlan",
            "device_type",
            "location",
            "purpose",
            "owner",
            "notes",
        ):
            if field in changes:
                setattr(asset, field, str(changes[field] or ""))
        ensure_asset_interface(db, asset, asset.ip_cidr.split("/", 1)[0], changes)
        print(f"已更新资产: {asset.ip_cidr}")


def scan_network(args: argparse.Namespace) -> None:
    ensure_schema()
    with session_scope() as db:
        job = run_scan(db, args.target, args.mode)
        print(f"扫描目标: {job.target}")
        print(f"模式: {job.mode}")
        print(f"地址数: {job.total}")
        print(f"在线: {job.online}")
        print(f"离线: {job.offline}")
        print(f"新增待确认IP: {job.new_unknown}")
        print(f"冲突: {job.conflicts}")
        print(f"耗时: {job.duration_ms} ms")


def export_assets(args: argparse.Namespace) -> None:
    ensure_schema()
    output_path = Path(args.output).resolve()
    with session_scope() as db:
        workbook = create_workbook(db, template=args.template)
        output_path.write_bytes(workbook.read())
    print(f"已导出: {output_path}")


def list_scans(args: argparse.Namespace) -> None:
    ensure_schema()
    with session_scope() as db:
        rows = [
            {
                "id": job.id,
                "target": job.target,
                "mode": job.mode,
                "online": job.online,
                "unknown": job.new_unknown,
                "conflicts": job.conflicts,
                "started": job.started_at.strftime("%Y-%m-%d %H:%M") if job.started_at else "",
            }
            for job in db.scalars(select(ScanJob).order_by(ScanJob.started_at.desc()).limit(args.limit)).all()
        ]
        print_table(
            rows,
            [
                ("id", "ID"),
                ("target", "目标"),
                ("mode", "模式"),
                ("online", "在线"),
                ("unknown", "待确认"),
                ("conflicts", "冲突"),
                ("started", "时间"),
            ],
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="网络资产中心命令行工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init-db", help="初始化数据库").set_defaults(func=init_db)
    clear_parser = subparsers.add_parser("clear-data", help="清空资产、网段、扫描和告警数据")
    clear_parser.add_argument("--yes", action="store_true", help="确认清空")
    clear_parser.set_defaults(func=clear_data)
    subparsers.add_parser("summary", help="查看资产统计").set_defaults(func=show_summary)

    assets_parser = subparsers.add_parser("assets", help="查询 IP 资产")
    assets_parser.add_argument("--status", choices=["在用", "闲置", "预留"])
    assets_parser.add_argument("--search", default="")
    assets_parser.add_argument("--sort", choices=["sequence", "ip"], default="sequence", help="排序字段：sequence 序号，ip 地址")
    assets_parser.add_argument("--limit", type=int, default=30)
    assets_parser.set_defaults(func=list_assets)

    add_parser = subparsers.add_parser("add-asset", help="新增 IP 资产")
    add_asset_arguments(add_parser, require_ip=True)
    add_parser.set_defaults(func=add_asset)

    update_parser = subparsers.add_parser("update-asset", help="修改 IP 资产")
    update_parser.add_argument("asset_id", type=int)
    add_asset_arguments(update_parser, require_ip=False)
    update_parser.set_defaults(func=update_asset)

    scan_parser = subparsers.add_parser("scan", help="扫描单个 IP 或 CIDR 网段")
    scan_parser.add_argument("target", help="单个 IP 或 CIDR，例如 192.168.1.100 或 192.168.1.0/24")
    scan_parser.add_argument("--mode", choices=["live"], default="live")
    scan_parser.set_defaults(func=scan_network)

    scans_parser = subparsers.add_parser("scans", help="查看扫描历史")
    scans_parser.add_argument("--limit", type=int, default=20)
    scans_parser.set_defaults(func=list_scans)

    export_parser = subparsers.add_parser("export-assets", help="导出资产 Excel")
    export_parser.add_argument("--output", default="资产清单.xlsx")
    export_parser.add_argument("--template", action="store_true")
    export_parser.set_defaults(func=export_assets)
    return parser


def add_asset_arguments(parser: argparse.ArgumentParser, require_ip: bool) -> None:
    default_text = "" if require_ip else None
    default_status = "闲置" if require_ip else None
    parser.add_argument("--ip", required=require_ip, help="IP地址，可写 10.24.8.50 或 10.24.8.50/24")
    parser.add_argument("--mask", default=default_text, help="掩码，可写 255.255.255.0 或 24")
    parser.add_argument("--status", choices=["在用", "闲置", "预留"], default=default_status)
    parser.add_argument("--gateway", default=default_text)
    parser.add_argument("--mac", default=default_text)
    parser.add_argument("--vlan", default=default_text)
    parser.add_argument("--device-type", choices=DEVICE_TYPES, default="其他" if require_ip else None)
    parser.add_argument("--location", default=default_text)
    parser.add_argument("--purpose", default=default_text)
    parser.add_argument("--owner", default=default_text)
    parser.add_argument("--notes", default=default_text)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
