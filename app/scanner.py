import ipaddress
import os
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Alert, IPAsset, Network, ScanJob
from .config import settings


FALLBACK_PORTS = settings.fallback_ports
SCAN_PENDING_NOTE = "扫描发现，待完善资产信息"


def pending_ip_alert(host: str, asset: IPAsset, online: bool) -> Alert:
    scan_state = "在线" if online else "离线"
    return Alert(
        alert_type="unknown_ip",
        severity="high" if online else "medium",
        title="发现待确认 IP",
        description=(
            f"{host} 已通过扫描发现，当前扫描结果为{scan_state}，"
            "尚未人工维护资产信息，请核验后补全。"
        ),
        ip_cidr=asset.ip_cidr,
    )


def _ping(ip: str, timeout_ms: int = 450) -> bool:
    if os.name == "nt":
        command = ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    else:
        command = ["ping", "-c", "1", "-W", "1", ip]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=1.8,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _tcp_fallback(ip: str, timeout: float = 0.18) -> bool:
    for port in FALLBACK_PORTS:
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def probe_host(ip: str) -> tuple[bool, str]:
    if _ping(ip):
        return True, "ICMP"
    if _tcp_fallback(ip):
        return True, "TCP fallback"
    return False, "unreachable"


def _mac_from_arp(ip: str) -> str:
    try:
        output = subprocess.run(
            ["arp", "-a", ip],
            capture_output=True,
            text=True,
            timeout=1.2,
            check=False,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    match = re.search(r"([0-9a-f]{2}(?:[-:][0-9a-f]{2}){5})", output, re.I)
    return match.group(1).replace("-", ":").upper() if match else ""


def normalize_scan_target(target: str) -> tuple[str, ipaddress._BaseNetwork]:
    value = str(target or "").strip()
    if not value:
        raise ValueError("请填写自定义扫描目标或选择至少一个已保存网段")
    try:
        if "/" in value:
            parsed = ipaddress.ip_network(value, strict=False)
            return str(parsed), parsed
        address = ipaddress.ip_address(value)
        prefix = 32 if address.version == 4 else 128
        parsed = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
        return str(address), parsed
    except ValueError as exc:
        raise ValueError("扫描目标格式不正确，请填写单个 IP 或 CIDR 网段") from exc


def overlapping_saved_networks(db: Session, target: str) -> list[Network]:
    _, parsed_target = normalize_scan_target(target)
    matches: list[Network] = []
    for network in db.scalars(select(Network).order_by(Network.id)).all():
        try:
            saved = ipaddress.ip_network(network.cidr, strict=False)
        except ValueError:
            continue
        if saved.version == parsed_target.version and saved.overlaps(parsed_target):
            matches.append(network)
    return matches


def scan_overlap_warnings(db: Session, target: str) -> list[str]:
    label, _ = normalize_scan_target(target)
    matches = overlapping_saved_networks(db, target)
    if not matches:
        return []
    names = "、".join(f"{network.name}({network.cidr})" for network in matches[:3])
    suffix = "等" if len(matches) > 3 else ""
    return [f"自定义扫描目标 {label} 与已保存网段 {names}{suffix} 存在重叠，已继续执行。"]


def find_scan_network(db: Session, target_network: ipaddress._BaseNetwork) -> Network | None:
    exact = db.scalar(select(Network).where(Network.cidr == str(target_network)))
    if exact is not None:
        return exact

    matches: list[tuple[int, Network]] = []
    for network in db.scalars(select(Network).order_by(Network.id)).all():
        try:
            saved = ipaddress.ip_network(network.cidr, strict=False)
        except ValueError:
            continue
        if saved.version != target_network.version or not saved.overlaps(target_network):
            continue
        if target_network.subnet_of(saved):
            matches.append((saved.prefixlen, network))
    if matches:
        return sorted(matches, key=lambda item: item[0], reverse=True)[0][1]
    return None


def scan_asset_prefix(parsed: ipaddress._BaseNetwork, network: Network | None) -> int:
    if network is None:
        return parsed.prefixlen
    try:
        return ipaddress.ip_network(network.cidr, strict=False).prefixlen
    except ValueError:
        return parsed.prefixlen


def assets_for_scan_scope(
    db: Session,
    network: Network | None,
    hosts: list[str],
) -> list[IPAsset]:
    host_set = set(hosts)
    assets = db.scalars(select(IPAsset)).all()
    return [asset for asset in assets if asset.ip_cidr.split("/", 1)[0] in host_set]


def run_scan(db: Session, target: str, mode: str = "live") -> ScanJob:
    started = time.perf_counter()
    target_label, parsed = normalize_scan_target(target)
    network = find_scan_network(db, parsed)
    hosts = [str(host) for host in parsed.hosts()]
    if len(hosts) > settings.max_scan_hosts:
        raise ValueError(f"单次扫描最多支持 {settings.max_scan_hosts} 个地址，请拆分网段后重试")

    if mode != "live":
        mode = "live"
    results: list[tuple[str, bool, str]] = []
    with ThreadPoolExecutor(max_workers=min(48, max(4, len(hosts)))) as pool:
        futures = {pool.submit(probe_host, host): host for host in hosts}
        for future in as_completed(futures):
            host = futures[future]
            try:
                online, method = future.result()
            except Exception:
                online, method = False, "error"
            results.append((host, online, method))

    scan_time = datetime.utcnow()
    existing = {
        asset.ip_cidr.split("/")[0]: asset
        for asset in assets_for_scan_scope(db, network, hosts)
    }
    unknown_count = 0
    new_asset_prefix = scan_asset_prefix(parsed, network)
    for host, online, _method in results:
        asset = existing.get(host)
        if asset is None:
            observed_mac = _mac_from_arp(host) if online else ""
            asset = IPAsset(
                ip_cidr=f"{host}/{new_asset_prefix}",
                network_id=network.id if network else None,
                status="在用" if online else "闲置",
                gateway=network.gateway if network else "",
                mac=observed_mac,
                vlan=network.vlan if network else "",
                device_type="其他",
                location="",
                purpose="",
                owner="",
                is_unknown=True,
                source="scan",
                observed_mac=observed_mac,
                is_online=online,
                last_scan_at=scan_time,
                notes=SCAN_PENDING_NOTE,
            )
            db.add(asset)
            existing[host] = asset
            unknown_count += 1
            db.add(pending_ip_alert(host, asset, online))
        elif asset is not None:
            asset.is_online = online
            asset.last_scan_at = scan_time
            if online and not asset.observed_mac:
                asset.observed_mac = _mac_from_arp(host)
            if online and asset.observed_mac and not asset.mac:
                asset.mac = asset.observed_mac

    db.flush()
    all_assets = assets_for_scan_scope(db, network, hosts)
    for asset in all_assets:
        asset.is_conflict = False
    mac_groups: dict[str, list[IPAsset]] = {}
    for asset in all_assets:
        mac = (asset.observed_mac or asset.mac).strip().upper()
        if mac and asset.is_online:
            mac_groups.setdefault(mac, []).append(asset)

    conflict_count = 0
    for mac, grouped in mac_groups.items():
        if len(grouped) > 1:
            conflict_count += len(grouped)
            for asset in grouped:
                asset.is_conflict = True
            db.add(
                Alert(
                    alert_type="mac_conflict",
                    severity="critical",
                    title="MAC 地址绑定异常",
                    description=f"MAC {mac} 同时出现在 {len(grouped)} 个 IP 上，可能存在冲突或 ARP 欺骗。",
                    ip_cidr=", ".join(asset.ip_cidr for asset in grouped),
                )
            )

    online_count = sum(1 for _, online, _ in results if online)
    total = len(hosts)
    job = ScanJob(
        target=target_label,
        mode=mode,
        status="completed",
        total=total,
        online=online_count,
        offline=max(total - online_count, 0),
        new_unknown=unknown_count,
        conflicts=conflict_count,
        duration_ms=max(1, int((time.perf_counter() - started) * 1000)),
        started_at=datetime.utcnow(),
        finished_at=datetime.utcnow(),
        detail="ICMP 探测失败后自动执行 TCP 端口探测；新发现 IP 已按资产模板加入资产清单。",
    )
    if network is not None:
        network.last_scan_at = scan_time
    db.add(job)
    db.commit()
    db.refresh(job)
    return job
