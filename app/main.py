import base64
import hashlib
import hmac
import ipaddress
import time
from collections import Counter
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook, load_workbook
from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .db import ensure_schema, get_db
from .models import Alert, Device, IPAsset, Network, NetworkInterface, ScanJob
from .scanner import run_scan, scan_overlap_warnings


app = FastAPI(title=settings.app_name, version="0.1.0")
BASE_DIR = Path(__file__).resolve().parent.parent
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


AssetStatus = Literal["在用", "闲置", "预留"]
DEVICE_TYPES = ["服务器", "虚拟机", "电脑", "存储", "交换机", "路由器", "防火墙", "打印机", "其他"]
DEVICE_TYPE_ALIASES = {
    "物理服务器": "服务器",
    "个人PC": "电脑",
    "存储设备": "存储",
    "网络设备": "交换机",
}
AUTH_COOKIE = "ipam_session"
SCAN_PENDING_NOTE = "扫描发现，待完善资产信息"


class LoginRequest(BaseModel):
    username: str
    password: str


class AssetCreate(BaseModel):
    ip_address: str = Field(
        validation_alias=AliasChoices("ip_address", "ip_cidr")
    )
    mask: str = ""
    status: AssetStatus = "闲置"
    gateway: str = ""
    mac: str = ""
    vlan: str = ""
    device_type: str = "其他"
    location: str = ""
    purpose: str = ""
    owner: str = ""
    notes: str = ""


class AssetUpdate(BaseModel):
    ip_address: str | None = None
    mask: str | None = None
    status: AssetStatus | None = None
    gateway: str | None = None
    mac: str | None = None
    vlan: str | None = None
    device_type: str | None = None
    location: str | None = None
    purpose: str | None = None
    owner: str | None = None
    notes: str | None = None


class AssetBulkUpdate(BaseModel):
    ids: list[int] = Field(min_length=1)
    values: AssetUpdate


class AssetBulkDelete(BaseModel):
    ids: list[int] = Field(min_length=1)


class ScanBulkDelete(BaseModel):
    ids: list[int] = Field(default_factory=list)
    all: bool = False


class AlertBulkResolve(BaseModel):
    ids: list[int] = Field(min_length=1)


class NetworkCreate(BaseModel):
    name: str
    cidr: str
    gateway: str = ""
    vlan: str = ""
    description: str = ""
    scan_interval: int = Field(default=60, ge=5, le=1440)
    enabled: bool = True


class NetworkUpdate(BaseModel):
    name: str | None = None
    cidr: str | None = None
    gateway: str | None = None
    vlan: str | None = None
    description: str | None = None
    scan_interval: int | None = Field(default=None, ge=5, le=1440)
    enabled: bool | None = None


class ScanRequest(BaseModel):
    target: str = ""
    network_ids: list[int] = Field(default_factory=list)
    mode: Literal["live"] = "live"


def session_signature(username: str, expires_at: int) -> str:
    message = f"{username}|{expires_at}".encode("utf-8")
    return hmac.new(settings.auth_secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def create_session_token(username: str) -> str:
    expires_at = int(time.time()) + max(settings.auth_token_days, 1) * 86400
    raw = f"{username}|{expires_at}|{session_signature(username, expires_at)}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def read_session_user(token: str | None) -> str | None:
    if not token:
        return None
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
        username, expires_text, signature = raw.split("|", 2)
        expires_at = int(expires_text)
    except (ValueError, UnicodeDecodeError):
        return None
    if expires_at < int(time.time()):
        return None
    expected = session_signature(username, expires_at)
    if not hmac.compare_digest(signature, expected):
        return None
    if username != settings.auth_username:
        return None
    return username


def serialize_dt(value: datetime | None) -> str | None:
    return value.isoformat(timespec="minutes") if value else None


def normalize_device_type(value: str | None) -> str:
    device_type = str(value or "").strip() or "其他"
    device_type = DEVICE_TYPE_ALIASES.get(device_type, device_type)
    return device_type if device_type in DEVICE_TYPES else "其他"


def prefix_from_mask(mask: str, version: int) -> int | None:
    value = str(mask or "").strip()
    if not value:
        return None
    if value.startswith("/"):
        value = value[1:]
    if value.isdigit():
        prefix = int(value)
        max_prefix = 32 if version == 4 else 128
        if 0 <= prefix <= max_prefix:
            return prefix
        raise ValueError("掩码前缀超出范围")
    if version != 4:
        raise ValueError("IPv6 掩码请使用前缀长度")
    try:
        return ipaddress.IPv4Network(f"0.0.0.0/{value}").prefixlen
    except ValueError as exc:
        raise ValueError("掩码格式不正确，请填写如 255.255.255.0 或 24") from exc


def mask_from_ip_cidr(ip_cidr: str) -> str:
    try:
        interface = ipaddress.ip_interface(ip_cidr)
    except ValueError:
        return ""
    if interface.version == 4:
        return str(interface.network.netmask)
    return str(interface.network.prefixlen)


def asset_ip_sort_value(row: dict) -> tuple[int, int | str]:
    try:
        address = ipaddress.ip_address(str(row.get("ip_address", "")).split("/", 1)[0])
        return address.version, int(address)
    except ValueError:
        return 9, str(row.get("ip_address", ""))


def normalize_asset_ip(
    db: Session,
    raw_ip: str,
    mask: str = "",
) -> tuple[str, ipaddress._BaseAddress, ipaddress._BaseNetwork]:
    value = raw_ip.strip()
    if not value:
        raise ValueError("IP地址不能为空")

    if "/" in value:
        interface = ipaddress.ip_interface(value)
        return str(interface), interface.ip, interface.network

    address = ipaddress.ip_address(value)
    prefix = prefix_from_mask(mask, address.version)
    if prefix is not None:
        interface = ipaddress.ip_interface(f"{address}/{prefix}")
        return str(interface), interface.ip, interface.network

    for network in db.scalars(select(Network).order_by(Network.id)).all():
        try:
            parsed_network = ipaddress.ip_network(network.cidr, strict=False)
        except ValueError:
            continue
        if address in parsed_network:
            return f"{address}/{parsed_network.prefixlen}", address, parsed_network

    prefix = 32 if address.version == 4 else 128
    interface = ipaddress.ip_interface(f"{address}/{prefix}")
    return str(interface), address, interface.network


def get_or_create_asset_network(
    db: Session,
    network: ipaddress._BaseNetwork,
    gateway: str = "",
    vlan: str = "",
) -> Network:
    network_row = db.scalar(select(Network).where(Network.cidr == str(network)))
    if network_row is None:
        network_row = Network(
            name=f"{network} 网段",
            cidr=str(network),
            gateway=gateway,
            vlan=vlan,
        )
        db.add(network_row)
        db.flush()
    return network_row


def asset_payload(asset: IPAsset) -> dict:
    interface = asset.interface
    device = interface.device if interface else None
    device_type = normalize_device_type(asset.device_type or (device.device_type if device else ""))
    location = asset.location or (device.location if device else "")
    purpose = asset.purpose or (device.purpose if device else "")
    owner = asset.owner or (device.owner if device else "")
    host_address = asset.ip_cidr.split("/", 1)[0]
    return {
        "id": asset.id,
        "sequence": asset.id,
        "ip_address": host_address,
        "ip_cidr": asset.ip_cidr,
        "mask": mask_from_ip_cidr(asset.ip_cidr),
        "status": asset.status,
        "gateway": asset.gateway or (interface.gateway if interface else ""),
        "mac": asset.mac or (interface.mac if interface else "") or asset.observed_mac,
        "vlan": asset.vlan or (interface.vlan if interface else ""),
        "device_type": device_type,
        "location": location,
        "purpose": purpose,
        "owner": owner,
        "notes": asset.notes or (device.notes if device else ""),
        "observed_mac": asset.observed_mac,
        "is_online": asset.is_online,
        "is_unknown": asset.is_unknown,
        "is_conflict": asset.is_conflict,
        "source": asset.source,
        "last_scan_at": serialize_dt(asset.last_scan_at),
        "device_id": device.id if device else None,
        "interface_id": interface.id if interface else None,
    }


def network_payload(network: Network, db: Session) -> dict:
    assets = db.scalars(select(IPAsset).where(IPAsset.network_id == network.id)).all()
    try:
        total = max(0, ipaddress.ip_network(network.cidr, strict=False).num_addresses - 2)
    except ValueError:
        total = 0
    used = sum(1 for asset in assets if asset.status == "在用")
    online = sum(1 for asset in assets if asset.is_online)
    return {
        "id": network.id,
        "name": network.name,
        "cidr": network.cidr,
        "gateway": network.gateway,
        "vlan": network.vlan,
        "description": network.description,
        "scan_interval": network.scan_interval,
        "enabled": network.enabled,
        "last_scan_at": serialize_dt(network.last_scan_at),
        "total": total,
        "used": used,
        "online": online,
        "utilization": round(used / total * 100, 1) if total else 0,
    }


def scan_payload(job: ScanJob) -> dict:
    return {
        "id": job.id,
        "target": job.target,
        "scan_type": job.scan_type,
        "mode": job.mode,
        "status": job.status,
        "total": job.total,
        "online": job.online,
        "offline": job.offline,
        "new_unknown": job.new_unknown,
        "conflicts": job.conflicts,
        "duration_ms": job.duration_ms,
        "started_at": serialize_dt(job.started_at),
        "finished_at": serialize_dt(job.finished_at),
        "detail": job.detail,
    }


def alert_payload(alert: Alert) -> dict:
    return {
        "id": alert.id,
        "alert_type": alert.alert_type,
        "severity": alert.severity,
        "title": alert.title,
        "description": alert.description,
        "ip_cidr": alert.ip_cidr,
        "status": alert.status,
        "created_at": serialize_dt(alert.created_at),
    }


@app.on_event("startup")
def startup() -> None:
    ensure_schema()


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in {
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth/me",
    }:
        if not read_session_user(request.cookies.get(AUTH_COOKIE)):
            return JSONResponse({"detail": "请先登录"}, status_code=401)
    return await call_next(request)


@app.get("/")
def index():
    return StreamingResponse((BASE_DIR / "static" / "index.html").open("rb"), media_type="text/html")


@app.post("/api/auth/login")
def login(payload: LoginRequest):
    username_ok = hmac.compare_digest(payload.username, settings.auth_username)
    password_ok = hmac.compare_digest(payload.password, settings.auth_password)
    if not (username_ok and password_ok):
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    max_age = max(settings.auth_token_days, 1) * 86400
    response = JSONResponse({"authenticated": True, "username": settings.auth_username})
    response.set_cookie(
        AUTH_COOKIE,
        create_session_token(settings.auth_username),
        httponly=True,
        max_age=max_age,
        samesite="lax",
    )
    return response


@app.post("/api/auth/logout")
def logout():
    response = JSONResponse({"authenticated": False})
    response.delete_cookie(AUTH_COOKIE, samesite="lax")
    return response


@app.get("/api/auth/me")
def current_user(request: Request):
    username = read_session_user(request.cookies.get(AUTH_COOKIE))
    return {"authenticated": bool(username), "username": username or ""}


@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_db)):
    networks = db.scalars(select(Network).order_by(Network.id)).all()
    assets = db.scalars(select(IPAsset)).all()
    open_alerts = db.scalars(select(Alert).where(Alert.status == "open").order_by(Alert.created_at.desc())).all()
    scans = db.scalars(select(ScanJob).order_by(ScanJob.started_at.desc()).limit(5)).all()
    total_addresses = sum(max(0, ipaddress.ip_network(network.cidr, strict=False).num_addresses - 2) for network in networks)
    used = sum(asset.status == "在用" for asset in assets)
    online = sum(asset.is_online for asset in assets)
    status_counts = Counter(asset.status for asset in assets)
    device_type_counts = Counter()
    for asset in assets:
        payload = asset_payload(asset)
        device_type_counts[payload["device_type"] or "未分类"] += 1

    device_total = sum(device_type_counts.values()) or 1
    severity_counts = Counter(alert.severity for alert in open_alerts)
    return {
        "summary": {
            "total_addresses": total_addresses,
            "used": used,
            "online": online,
            "offline": max(used - online, 0),
            "unknown": sum(asset.is_unknown for asset in assets),
            "conflicts": sum(asset.is_conflict for asset in assets),
            "open_alerts": len(open_alerts),
            "utilization": round(used / total_addresses * 100, 1) if total_addresses else 0,
        },
        "visuals": {
            "asset_status": [
                {"label": "在用", "value": status_counts.get("在用", 0), "tone": "teal"},
                {"label": "闲置", "value": status_counts.get("闲置", 0), "tone": "gray"},
                {"label": "预留", "value": status_counts.get("预留", 0), "tone": "blue"},
            ],
            "device_state": [
                {"label": "在线", "value": online, "tone": "teal"},
                {"label": "离线", "value": max(used - online, 0), "tone": "gray"},
                {"label": "待确认", "value": sum(asset.is_unknown for asset in assets), "tone": "amber"},
                {"label": "冲突", "value": sum(asset.is_conflict for asset in assets), "tone": "red"},
            ],
            "device_types": [
                {
                    "label": label,
                    "value": value,
                    "percent": round(value / device_total * 100, 1),
                }
                for label, value in device_type_counts.most_common(6)
            ],
            "alert_severity": [
                {"label": "严重", "value": severity_counts.get("critical", 0), "tone": "red"},
                {"label": "高", "value": severity_counts.get("high", 0), "tone": "amber"},
                {"label": "中", "value": severity_counts.get("medium", 0), "tone": "brown"},
                {"label": "低", "value": severity_counts.get("low", 0), "tone": "blue"},
            ],
        },
        "networks": [network_payload(network, db) for network in networks],
        "scans": [scan_payload(scan) for scan in scans],
        "alerts": [alert_payload(alert) for alert in open_alerts[:6]],
    }


@app.get("/api/assets")
def list_assets(
    search: str = "",
    status: str = "",
    sort: str = "sequence",
    order: str = "asc",
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_db),
):
    assets = db.scalars(select(IPAsset).order_by(IPAsset.id)).all()
    rows = [asset_payload(asset) for asset in assets]
    query = search.strip().lower()
    if query:
        rows = [
            row
            for row in rows
            if query in " ".join(
                str(row.get(key, ""))
                for key in (
                    "ip_address",
                    "device_type",
                    "location",
                    "purpose",
                    "owner",
                    "vlan",
                )
            ).lower()
        ]
    if status:
        rows = [row for row in rows if row["status"] == status]
    reverse = order == "desc"
    if sort in {"ip", "ip_address"}:
        rows.sort(key=asset_ip_sort_value, reverse=reverse)
    else:
        rows.sort(key=lambda row: int(row["sequence"] or 0), reverse=reverse)
    page_size = min(max(page_size, 10), 500)
    total = len(rows)
    total_pages = max((total + page_size - 1) // page_size, 1)
    page = min(max(page, 1), total_pages)
    start = (page - 1) * page_size
    return {
        "items": rows[start : start + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def find_asset_by_host(
    db: Session,
    host: str,
    exclude_id: int | None = None,
) -> IPAsset | None:
    assets = db.scalars(select(IPAsset)).all()
    for asset in assets:
        if exclude_id is not None and asset.id == exclude_id:
            continue
        if asset.ip_cidr.split("/", 1)[0] == host:
            return asset
    return None


def ensure_asset_interface(
    db: Session,
    asset: IPAsset,
    host: str,
    fields: dict,
) -> NetworkInterface | None:
    interface = asset.interface
    mac = str(fields.get("mac") or "").strip()

    if interface is None and mac:
        interface = db.scalar(
            select(NetworkInterface).where(NetworkInterface.mac == mac)
        )

    has_profile = any(
        str(fields.get(key) or "").strip()
        for key in ("location", "purpose", "owner", "notes")
    ) or str(fields.get("device_type") or "").strip() not in {"", "其他"}
    has_interface_data = any(
        str(fields.get(key) or "").strip() for key in ("mac", "vlan", "gateway")
    )
    if interface is None and not has_profile and not has_interface_data:
        return None

    if interface is None:
        device = Device(
            hostname=f"asset-{host.replace('.', '-')}",
            device_type=str(fields.get("device_type") or "其他"),
            location=str(fields.get("location") or ""),
            purpose=str(fields.get("purpose") or ""),
            owner=str(fields.get("owner") or ""),
            notes=str(fields.get("notes") or ""),
        )
        db.add(device)
        db.flush()
        interface = NetworkInterface(
            device_id=device.id,
            name="默认网卡",
            mac=mac,
            vlan=str(fields.get("vlan") or ""),
            gateway=str(fields.get("gateway") or ""),
        )
        db.add(interface)
        db.flush()

    if "mac" in fields:
        interface.mac = str(fields["mac"] or "").strip()
    if "vlan" in fields:
        interface.vlan = str(fields["vlan"] or "").strip()
    if "gateway" in fields:
        interface.gateway = str(fields["gateway"] or "").strip()
    asset.interface_id = interface.id
    return interface


def resolve_pending_ip_alerts(
    db: Session,
    asset: IPAsset,
    *ip_cidrs: str,
) -> None:
    refs = {value for value in (asset.ip_cidr, *ip_cidrs) if value}
    hosts = {value.split("/", 1)[0] for value in refs}
    if not refs and not hosts:
        return

    now = datetime.utcnow()
    alerts = db.scalars(
        select(Alert).where(
            Alert.alert_type == "unknown_ip",
            Alert.status == "open",
        )
    ).all()
    for alert in alerts:
        alert_host = alert.ip_cidr.split("/", 1)[0]
        if alert.ip_cidr in refs or alert_host in hosts:
            alert.status = "resolved"
            alert.resolved_at = now


def apply_asset_changes(
    db: Session,
    asset: IPAsset,
    changes: dict,
    allow_ip_change: bool = True,
) -> None:
    previous_ip_cidr = asset.ip_cidr
    if "device_type" in changes:
        changes["device_type"] = normalize_device_type(changes["device_type"])
    if "ip_address" in changes and not allow_ip_change:
        raise ValueError("批量编辑不支持修改 IP地址")

    should_update_address = (
        ("ip_address" in changes and changes["ip_address"])
        or ("mask" in changes and changes["mask"])
    )
    if should_update_address:
        raw_ip = str(changes.get("ip_address") or asset.ip_cidr.split("/", 1)[0])
        normalized, address, network_range = normalize_asset_ip(
            db, raw_ip, str(changes.get("mask") or "")
        )
        if find_asset_by_host(db, str(address), exclude_id=asset.id):
            raise ValueError(f"{address} 已存在")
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

    ensure_asset_interface(
        db,
        asset,
        asset.ip_cidr.split("/", 1)[0],
        changes,
    )
    if changes:
        resolve_pending_ip_alerts(db, asset, previous_ip_cidr)
    if changes and (asset.is_unknown or asset.source == "scan"):
        asset.is_unknown = False
        asset.source = "manual"
        if asset.notes == SCAN_PENDING_NOTE:
            asset.notes = ""
        if asset.interface and asset.interface.device and asset.interface.device.notes == SCAN_PENDING_NOTE:
            asset.interface.device.notes = ""


@app.post("/api/assets")
def create_asset(payload: AssetCreate, db: Session = Depends(get_db)):
    try:
        normalized, address, network_range = normalize_asset_ip(db, payload.ip_address, payload.mask)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"IP地址或掩码格式不正确：{exc}") from exc
    if find_asset_by_host(db, str(address)):
        raise HTTPException(status_code=409, detail="该 IP 已存在")

    fields = payload.model_dump()
    fields["device_type"] = normalize_device_type(fields["device_type"])
    network = get_or_create_asset_network(
        db, network_range, payload.gateway, payload.vlan
    )
    asset = IPAsset(
        ip_cidr=normalized,
        status=payload.status,
        network_id=network.id,
        gateway=payload.gateway,
        mac=payload.mac,
        vlan=payload.vlan,
        device_type=fields["device_type"],
        location=payload.location,
        purpose=payload.purpose,
        owner=payload.owner,
        notes=payload.notes,
        source="manual",
    )
    db.add(asset)
    db.flush()
    ensure_asset_interface(db, asset, str(address), fields)
    db.commit()
    db.refresh(asset)
    return asset_payload(asset)


@app.patch("/api/assets/bulk")
def bulk_update_assets(
    payload: AssetBulkUpdate,
    db: Session = Depends(get_db),
):
    ids = list(dict.fromkeys(payload.ids))
    changes = payload.values.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="请选择至少一个要批量修改的字段")

    assets = db.scalars(select(IPAsset).where(IPAsset.id.in_(ids))).all()
    assets_by_id = {asset.id: asset for asset in assets}
    missing = [asset_id for asset_id in ids if asset_id not in assets_by_id]
    if missing:
        raise HTTPException(status_code=404, detail=f"资产不存在：{', '.join(map(str, missing))}")

    try:
        for asset_id in ids:
            apply_asset_changes(
                db,
                assets_by_id[asset_id],
                dict(changes),
                allow_ip_change=False,
            )
    except ValueError as exc:
        db.rollback()
        detail = str(exc)
        status_code = 409 if "已存在" in detail else 422
        raise HTTPException(status_code=status_code, detail=detail) from exc

    db.commit()
    updated = [assets_by_id[asset_id] for asset_id in ids]
    return {"updated": len(updated), "items": [asset_payload(asset) for asset in updated]}


@app.delete("/api/assets/bulk")
def bulk_delete_assets(
    payload: AssetBulkDelete,
    db: Session = Depends(get_db),
):
    ids = list(dict.fromkeys(payload.ids))
    assets = db.scalars(select(IPAsset).where(IPAsset.id.in_(ids))).all()
    assets_by_id = {asset.id: asset for asset in assets}
    missing = [asset_id for asset_id in ids if asset_id not in assets_by_id]
    if missing:
        raise HTTPException(status_code=404, detail=f"资产不存在：{', '.join(map(str, missing))}")

    for asset_id in ids:
        db.delete(assets_by_id[asset_id])
    db.commit()
    return {"deleted": len(ids)}


@app.get("/api/assets/{asset_id}")
def get_asset(asset_id: int, db: Session = Depends(get_db)):
    asset = db.get(IPAsset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="资产不存在")
    return asset_payload(asset)


@app.patch("/api/assets/{asset_id}")
def update_asset(
    asset_id: int,
    payload: AssetUpdate,
    db: Session = Depends(get_db),
):
    asset = db.get(IPAsset, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="资产不存在")

    changes = payload.model_dump(exclude_unset=True)
    try:
        apply_asset_changes(db, asset, changes)
    except ValueError as exc:
        detail = str(exc)
        status_code = 409 if "已存在" in detail else 422
        if status_code == 422 and ("IP" in detail or "掩码" in detail):
            detail = f"IP地址或掩码格式不正确：{detail}"
        raise HTTPException(status_code=status_code, detail=detail) from exc
    db.commit()
    db.refresh(asset)
    return asset_payload(asset)


@app.get("/api/networks")
def list_networks(db: Session = Depends(get_db)):
    return {"items": [network_payload(network, db) for network in db.scalars(select(Network).order_by(Network.id)).all()]}


@app.post("/api/networks")
def create_network(payload: NetworkCreate, db: Session = Depends(get_db)):
    try:
        cidr = str(ipaddress.ip_network(payload.cidr, strict=False))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="网段格式不正确，请填写如 10.24.8.0/24") from exc
    if db.scalar(select(Network).where(Network.cidr == cidr)):
        raise HTTPException(status_code=409, detail="该网段已存在")
    network = Network(**payload.model_dump(exclude={"cidr"}), cidr=cidr)
    db.add(network)
    db.commit()
    db.refresh(network)
    return network_payload(network, db)


@app.get("/api/networks/{network_id}")
def get_network(network_id: int, db: Session = Depends(get_db)):
    network = db.get(Network, network_id)
    if network is None:
        raise HTTPException(status_code=404, detail="网段不存在")
    return network_payload(network, db)


@app.patch("/api/networks/{network_id}")
def update_network(
    network_id: int,
    payload: NetworkUpdate,
    db: Session = Depends(get_db),
):
    network = db.get(Network, network_id)
    if network is None:
        raise HTTPException(status_code=404, detail="网段不存在")

    changes = payload.model_dump(exclude_unset=True)
    if "cidr" in changes:
        try:
            cidr = str(ipaddress.ip_network(str(changes["cidr"]), strict=False))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="网段格式不正确，请填写如 10.24.8.0/24") from exc
        existing = db.scalar(select(Network).where(Network.cidr == cidr))
        if existing is not None and existing.id != network.id:
            raise HTTPException(status_code=409, detail="该网段已存在")
        network.cidr = cidr

    for field in ("name", "gateway", "vlan", "description", "scan_interval", "enabled"):
        if field in changes:
            setattr(network, field, changes[field])

    db.commit()
    db.refresh(network)
    return network_payload(network, db)


@app.delete("/api/networks/{network_id}")
def delete_network(network_id: int, db: Session = Depends(get_db)):
    network = db.get(Network, network_id)
    if network is None:
        raise HTTPException(status_code=404, detail="网段不存在")

    assets = db.scalars(select(IPAsset).where(IPAsset.network_id == network.id)).all()
    asset_count = len(assets)
    for asset in assets:
        asset.network_id = None
    db.delete(network)
    db.commit()
    return {"deleted": True, "detached_assets": asset_count}


@app.get("/api/scans")
def list_scans(limit: int = 200, db: Session = Depends(get_db)):
    limit = min(max(limit, 1), 1000)
    jobs = db.scalars(select(ScanJob).order_by(ScanJob.started_at.desc()).limit(limit)).all()
    return {"items": [scan_payload(job) for job in jobs]}


@app.delete("/api/scans/bulk")
def bulk_delete_scans(
    payload: ScanBulkDelete,
    db: Session = Depends(get_db),
):
    if payload.all:
        result = db.execute(delete(ScanJob))
        db.commit()
        return {"deleted": result.rowcount or 0}

    ids = list(dict.fromkeys(payload.ids))
    if not ids:
        raise HTTPException(status_code=422, detail="请选择要删除的扫描任务，或选择清空全部")

    jobs = db.scalars(select(ScanJob).where(ScanJob.id.in_(ids))).all()
    jobs_by_id = {job.id: job for job in jobs}
    missing = [job_id for job_id in ids if job_id not in jobs_by_id]
    if missing:
        raise HTTPException(status_code=404, detail=f"扫描任务不存在：{', '.join(map(str, missing))}")

    for job_id in ids:
        db.delete(jobs_by_id[job_id])
    db.commit()
    return {"deleted": len(ids)}


@app.post("/api/scans/run")
def start_scan(payload: ScanRequest, db: Session = Depends(get_db)):
    try:
        targets: list[str] = []
        warnings: list[str] = []
        if payload.target.strip():
            targets = [payload.target.strip()]
            warnings = scan_overlap_warnings(db, payload.target)
        else:
            if not payload.network_ids:
                raise HTTPException(status_code=422, detail="请填写自定义扫描目标或选择至少一个已保存网段")
            networks = db.scalars(
                select(Network)
                .where(Network.id.in_(payload.network_ids))
                .order_by(Network.id)
            ).all()
            if len(networks) != len(set(payload.network_ids)):
                raise HTTPException(status_code=404, detail="选择的网段不存在")
            targets = [network.cidr for network in networks]

        jobs = [scan_payload(run_scan(db, target, payload.mode)) for target in targets]
        return {"items": jobs, "warnings": warnings}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/alerts")
def list_alerts(include_resolved: bool = False, db: Session = Depends(get_db)):
    query = select(Alert).order_by(Alert.created_at.desc())
    if not include_resolved:
        query = query.where(Alert.status == "open")
    return {"items": [alert_payload(alert) for alert in db.scalars(query).all()]}


@app.patch("/api/alerts/bulk/resolve")
def bulk_resolve_alerts(
    payload: AlertBulkResolve,
    db: Session = Depends(get_db),
):
    ids = list(dict.fromkeys(payload.ids))
    alerts = db.scalars(select(Alert).where(Alert.id.in_(ids))).all()
    alerts_by_id = {alert.id: alert for alert in alerts}
    missing = [alert_id for alert_id in ids if alert_id not in alerts_by_id]
    if missing:
        raise HTTPException(status_code=404, detail=f"告警不存在：{', '.join(map(str, missing))}")

    now = datetime.utcnow()
    resolved = 0
    for alert_id in ids:
        alert = alerts_by_id[alert_id]
        if alert.status != "resolved":
            alert.status = "resolved"
            alert.resolved_at = now
            resolved += 1
    db.commit()
    return {"resolved": resolved}


@app.patch("/api/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: int, db: Session = Depends(get_db)):
    alert = db.get(Alert, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="告警不存在")
    alert.status = "resolved"
    alert.resolved_at = datetime.utcnow()
    db.commit()
    return alert_payload(alert)


def create_workbook(db: Session, template: bool = False) -> BytesIO:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "资产清单"
    headers = [
        "序号",
        "IP地址",
        "状态",
        "掩码",
        "网关",
        "MAC",
        "VLAN",
        "所属设备类型",
        "所属设备位置",
        "用途",
        "责任人",
        "备注",
    ]
    sheet.append(headers)
    if not template:
        for asset in db.scalars(select(IPAsset).order_by(IPAsset.id)).all():
            row = asset_payload(asset)
            sheet.append(
                [
                    row["sequence"],
                    row["ip_address"].split("/", 1)[0],
                    row["status"],
                    row["mask"],
                    row["gateway"],
                    row["mac"],
                    row["vlan"],
                    row["device_type"],
                    row["location"],
                    row["purpose"],
                    row["owner"],
                    row["notes"],
                ]
            )
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output


@app.get("/api/export/assets")
def export_assets(template: bool = False, db: Session = Depends(get_db)):
    output = create_workbook(db, template)
    filename = "资产清单导入模板.xlsx" if template else "资产清单.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="ipam-assets.xlsx"; filename*=UTF-8\'\'{quote(filename)}'
            )
        },
    )


@app.post("/api/import/assets")
async def import_assets(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status_code=415, detail="仅支持 .xlsx 或 .xlsm 文件")
    workbook = load_workbook(BytesIO(await file.read()), read_only=True, data_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        return {"created": 0, "skipped": 0, "errors": ["文件没有数据"]}
    headers = [str(value or "").strip() for value in rows[0]]
    index = {header: position for position, header in enumerate(headers)}
    ip_header = "IP地址" if "IP地址" in index else "IP地址:CIDR"
    if ip_header not in index:
        raise HTTPException(status_code=422, detail="缺少必填列：IP地址")

    created = 0
    skipped = 0
    errors: list[str] = []
    for row_number, values in enumerate(rows[1:], start=2):
        def value(header: str, fallback: str = "") -> str:
            position = index.get(header)
            return str(values[position]).strip() if position is not None and position < len(values) and values[position] is not None else fallback

        raw_ip = values[index[ip_header]] if index[ip_header] < len(values) else None
        if not raw_ip:
            skipped += 1
            continue
        try:
            ip_cidr, address, network_range = normalize_asset_ip(
                db, str(raw_ip).strip(), value("掩码")
            )
            if find_asset_by_host(db, str(address)):
                skipped += 1
                continue

            status = value("状态", value("IP状态", "闲置"))
            is_unknown = status == "未知"
            if is_unknown:
                status = "闲置"
            if status not in {"在用", "闲置", "预留"}:
                raise ValueError("状态必须是：在用、闲置、预留")

            fields = {
                "gateway": value("网关"),
                "mac": value("MAC"),
                "vlan": value("VLAN"),
                "device_type": normalize_device_type(value("所属设备类型", "其他")),
                "location": value("所属设备位置", value("设备位置")),
                "purpose": value("用途"),
                "owner": value("责任人"),
                "notes": value("备注"),
            }
            network = get_or_create_asset_network(
                db, network_range, fields["gateway"], fields["vlan"]
            )
            asset = IPAsset(
                ip_cidr=ip_cidr,
                status=status,
                gateway=fields["gateway"],
                mac=fields["mac"],
                vlan=fields["vlan"],
                device_type=fields["device_type"],
                location=fields["location"],
                purpose=fields["purpose"],
                owner=fields["owner"],
                network_id=network.id,
                notes=fields["notes"],
                is_unknown=is_unknown,
                source="import",
            )
            db.add(asset)
            db.flush()
            ensure_asset_interface(db, asset, str(address), fields)
            created += 1
        except (ValueError, TypeError) as exc:
            errors.append(f"第 {row_number} 行：{exc}")
    db.commit()
    return {"created": created, "skipped": skipped, "errors": errors[:20]}
