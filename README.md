# 网络资产中心

一个面向内网运维的轻量 IP 地址管理与安全巡检工具。

## 文档入口

- [Windows 使用手册](docs/windows-usage.md)
- [Kylin V10 SP3 服务器部署手册](docs/kylin-v10sp3-deployment.md)

## 已实现

- IP 资产管理：按序号、IP地址、状态、掩码、网关、MAC、VLAN、所属设备类型、所属设备位置、用途、责任人、备注维护
- 序号管理：序号由系统自动生成，资产表默认按序号排序，也可点击序号或 IP 地址表头排序
- 手动编辑：资产列表可直接打开编辑窗口，修改后保存；编辑时不显示序号，IP地址重复时会拦截；扫描发现的待完善资产保存后会自动转为人工维护资产
- 分页浏览：资产清单支持每页 25、50、100、200、500 条显示，并可翻页查看全部资产
- 批量维护：资产清单支持多选后批量编辑、批量删除；删除前需要二次确认
- 简单登录：默认账号 `admin`，密码 `admin123`
- 设备类型选项：服务器、虚拟机、电脑、存储、交换机、路由器、防火墙、打印机、其他
- 数据库：推荐 PostgreSQL，设备、网卡、IP 资产均预留 JSON 扩展字段；本地体验可用 SQLite
- 程序形态：Web 管理台为主，CLI 命令行辅助巡检和批量操作
- 网段批量维护：新增、编辑、删除网段，维护扫描周期、VLAN、网关；删除前需要二次确认
- 自动扫描接口：ICMP/PING 优先，失败后回退 TCP 端口探测，兼容禁 Ping 环境；扫描目标支持单个 IP 或 CIDR 网段
- 扫描结果回写：新发现 IP 会按模板字段加入资产清单；在线默认在用，离线默认闲置，并先标记为陌生待确认
- 扫描历史：支持勾选删除扫描任务，也可一键清空全部历史记录
- Excel：下载资产导入模板、导出清单、批量导入 `.xlsx`；模板字段与 IP 资产页面一致
- 可视化报表：地址使用率、在线/离线、IP状态分布、设备类型分布、告警级别分布
- 安全告警：待确认 IP、MAC 绑定异常、离线设备处理

## 本地启动

没有 PostgreSQL 时，可以先用 SQLite 快速体验：

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

浏览器打开 `http://127.0.0.1:8000`，默认登录账号为 `admin`，密码为 `admin123`。

首次启动会自动创建空的 `ipam.db`。升级已有数据库时会自动补充资产字段。实时扫描会对目标 IP 或网段执行探测，并在发现在线主机后自动按模板加入资产清单。

如需修改默认登录信息，可在 `.env` 中设置：

```powershell
AUTH_USERNAME=admin
AUTH_PASSWORD=admin123
AUTH_SECRET=please-change-this-secret
```

## 推荐使用 PostgreSQL

```powershell
docker compose up -d postgres
$env:DATABASE_URL = "postgresql+psycopg://ipam:ipam_password@127.0.0.1:5432/ipam"
uvicorn app.main:app --reload
```

也可以复制 `.env.example` 为 `.env`，再按需要修改数据库连接：

```powershell
Copy-Item .env.example .env
```

## CLI 辅助命令

初始化数据库：

```powershell
python -m app.cli init-db
```

清空已有资产、网段、扫描和告警数据：

```powershell
python -m app.cli clear-data --yes
```

查看统计：

```powershell
python -m app.cli summary
```

查询资产：

```powershell
python -m app.cli assets --status 在用
python -m app.cli assets --search 192.168.1
python -m app.cli assets --sort ip
```

新增资产：

```powershell
python -m app.cli add-asset --ip 192.168.1.50 --mask 255.255.255.0 --status 在用 --gateway 192.168.1.1 --mac 00:25:96:FF:18:42 --vlan "VLAN 10" --device-type 服务器 --location "A栋 3F 机房" --purpose 核心服务 --owner 陈思远
```

修改资产：

```powershell
python -m app.cli update-asset 7 --status 预留 --notes "维护窗口保留"
python -m app.cli update-asset 7 --mask 24
```

扫描单个 IP 或 CIDR 网段。实时扫描发现新 IP 后，会按导入模板字段自动加入资产清单：

```powershell
python -m app.cli scan 192.168.1.100 --mode live
python -m app.cli scan 192.168.1.0/24 --mode live
```

导出 Excel：

```powershell
python -m app.cli export-assets --output 资产清单.xlsx
python -m app.cli export-assets --template --output 资产清单导入模板.xlsx
```

## 跨平台扫描说明

- Windows 使用 `ping -n 1 -w`
- Linux/macOS 使用 `ping -c 1 -W`
- PING 不通时自动尝试 TCP 端口，默认端口由 `SCAN_FALLBACK_PORTS` 配置
- 单次扫描最大地址数由 `MAX_SCAN_HOSTS` 控制，默认 512
- 扫描任务可填写自定义目标，例如 `192.168.1.100` 或 `10.0.0.0/24`
- 自定义目标与已保存网段重叠时只提示警告，不阻止扫描；未填写自定义目标时，使用勾选的已保存网段
- 新发现的 IP 会进入资产清单：`IP地址、状态、掩码、网关、MAC、VLAN、所属设备类型、所属设备位置、用途、责任人、备注` 字段与导入模板一致；在线默认状态为在用，离线默认状态为闲置，并先标记为陌生待确认

## 后续生产化建议

- 使用 APScheduler 或 Celery + Redis 执行周期扫描，避免把长时间任务放进 HTTP 请求
- 生产环境接入交换机 SNMP、DHCP、ARP 表与 NAC 设备，补齐 MAC 到物理端口的定位
- 增加 RBAC、审计日志、LDAP/AD 登录和告警通知渠道
- 将扫描结果、资产变更和告警事件拆成独立历史表，支持趋势报表
