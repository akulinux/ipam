from datetime import datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hostname: Mapped[str] = mapped_column(String(120), index=True)
    device_type: Mapped[str] = mapped_column(String(80), default="其他")
    location: Mapped[str] = mapped_column(String(160), default="")
    purpose: Mapped[str] = mapped_column(String(160), default="")
    owner: Mapped[str] = mapped_column(String(80), default="")
    department: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(24), default="online")
    notes: Mapped[str] = mapped_column(Text, default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    interfaces: Mapped[list["NetworkInterface"]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )


class NetworkInterface(Base):
    __tablename__ = "network_interfaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    name: Mapped[str] = mapped_column(String(80), default="默认网卡")
    mac: Mapped[str] = mapped_column(String(32), default="")
    vlan: Mapped[str] = mapped_column(String(32), default="")
    gateway: Mapped[str] = mapped_column(String(64), default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    device: Mapped[Device] = relationship(back_populates="interfaces")
    assets: Mapped[list["IPAsset"]] = relationship(back_populates="interface")


class Network(Base):
    __tablename__ = "networks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    cidr: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    gateway: Mapped[str] = mapped_column(String(64), default="")
    vlan: Mapped[str] = mapped_column(String(32), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    scan_interval: Mapped[int] = mapped_column(Integer, default=60)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_scan_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class IPAsset(Base):
    __tablename__ = "ip_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ip_cidr: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(24), default="闲置")
    interface_id: Mapped[int] = mapped_column(
        ForeignKey("network_interfaces.id"), nullable=True, index=True
    )
    network_id: Mapped[int] = mapped_column(
        ForeignKey("networks.id"), nullable=True, index=True
    )
    gateway: Mapped[str] = mapped_column(String(64), default="")
    mac: Mapped[str] = mapped_column(String(32), default="")
    vlan: Mapped[str] = mapped_column(String(32), default="")
    device_type: Mapped[str] = mapped_column(String(80), default="")
    location: Mapped[str] = mapped_column(String(160), default="")
    purpose: Mapped[str] = mapped_column(String(160), default="")
    owner: Mapped[str] = mapped_column(String(80), default="")
    extra_data: Mapped[dict] = mapped_column(JSON, default=dict)
    observed_mac: Mapped[str] = mapped_column(String(32), default="")
    is_online: Mapped[bool] = mapped_column(Boolean, default=False)
    is_unknown: Mapped[bool] = mapped_column(Boolean, default=False)
    is_conflict: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(24), default="manual")
    last_scan_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    interface: Mapped[NetworkInterface] = relationship(back_populates="assets")


class ScanJob(Base):
    __tablename__ = "scan_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target: Mapped[str] = mapped_column(String(120))
    scan_type: Mapped[str] = mapped_column(String(48), default="ICMP + TCP fallback")
    mode: Mapped[str] = mapped_column(String(24), default="live")
    status: Mapped[str] = mapped_column(String(24), default="completed")
    total: Mapped[int] = mapped_column(Integer, default=0)
    online: Mapped[int] = mapped_column(Integer, default=0)
    offline: Mapped[int] = mapped_column(Integer, default=0)
    new_unknown: Mapped[int] = mapped_column(Integer, default=0)
    conflicts: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="")


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alert_type: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(String(24), default="medium")
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    ip_cidr: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(24), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    resolved_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
