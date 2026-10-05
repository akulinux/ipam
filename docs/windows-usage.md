# Windows 使用手册

本文适用于在当前 Windows 工作站上运行、测试和日常使用网络资产中心。

## 1. 快速启动

打开 PowerShell，进入项目目录：

```powershell
cd C:\Users\GU\Documents\beijia
```

首次运行建议创建虚拟环境：

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

如 PowerShell 阻止激活脚本，可在当前用户范围放开脚本执行：

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\.venv\Scripts\Activate.ps1
```

启动 Web 服务：

```powershell
uvicorn app.main:app --reload
```

浏览器打开：

```text
http://127.0.0.1:8000
```

默认登录账号：

```text
用户名：admin
密码：admin123
```

停止服务时，在运行 `uvicorn` 的 PowerShell 窗口按 `Ctrl+C`。

## 2. 配置文件

项目会读取根目录下的 `.env` 文件。可从模板复制：

```powershell
Copy-Item .env.example .env
```

常用配置：

```env
APP_NAME=网络资产中心
AUTH_USERNAME=admin
AUTH_PASSWORD=admin123
AUTH_SECRET=please-change-this-secret
DATABASE_URL=sqlite:///./ipam.db
SCAN_FALLBACK_PORTS=443,80,22,3389
MAX_SCAN_HOSTS=512
```

字段说明：

- `AUTH_USERNAME`：登录用户名。
- `AUTH_PASSWORD`：登录密码，正式使用请修改默认值。
- `AUTH_SECRET`：登录 Cookie 签名密钥，正式使用请改成随机长字符串。
- `DATABASE_URL`：数据库连接地址。Windows 本地体验可用 SQLite。
- `SCAN_FALLBACK_PORTS`：Ping 不通时用于 TCP 探测的端口。
- `MAX_SCAN_HOSTS`：单次扫描允许的最大地址数。

修改 `.env` 后需要重启 `uvicorn`。

## 3. 数据库选择

### SQLite 本地体验

默认配置为：

```env
DATABASE_URL=sqlite:///./ipam.db
```

首次启动会自动创建 `ipam.db`，适合单机测试和小规模体验。

### PostgreSQL 本地测试

如已安装 Docker Desktop，可启动项目自带 PostgreSQL：

```powershell
docker compose up -d postgres
```

`.env` 中配置：

```env
DATABASE_URL=postgresql+psycopg://ipam:ipam_password@127.0.0.1:5432/ipam
```

再重启 Web 服务：

```powershell
uvicorn app.main:app --reload
```

## 4. 页面功能使用

### 登录和退出

进入 `http://127.0.0.1:8000` 后输入账号密码登录。

右上角显示当前用户头像和用户名。点击头像或用户名后，会展开账户菜单，里面显示版本信息和退出登录按钮。

### 资源总览

资源总览用于查看整体状态：

- 地址总量
- 在线设备
- 待处理告警
- 资产利用率
- 设备状态图
- IP 状态分布
- 设备类型分布
- 最近扫描任务

### 资产清单

资产字段包括：

- 序号
- IP地址
- 状态：在用、闲置、预留
- 掩码
- 网关
- MAC
- VLAN
- 所属设备类型
- 所属设备位置
- 用途
- 责任人
- 备注

注意事项：

- 序号由系统自动生成，编辑窗口中不会出现序号字段。
- 资产表默认按序号排序。
- 可点击“序号”或“IP地址”列进行升序、降序排序。
- 设备类型只能选择：服务器、虚拟机、电脑、存储、交换机、路由器、防火墙、打印机、其他。
- 扫描发现的新 IP 会先进入资产清单，在线默认在用，离线默认闲置，并标记为陌生待确认；手动补全信息并保存后，会转为人工维护资产。

常用操作：

- 新增资产：点击“新增资产”，填写 IP 和资产字段后保存。
- 编辑资产：点击行尾编辑按钮，修改字段后保存。
- 搜索资产：顶部搜索框支持按 IP、设备类型、位置、用途、责任人、VLAN 等检索。
- 状态过滤：点击“全部、在用、闲置、预留”筛选资产。
- 分页查看：可选择每页 25、50、100、200、500 条，并进行翻页。
- 批量编辑：勾选多条资产，点击“批量编辑”，只修改勾选字段。
- 批量删除：勾选多条资产，点击“删除选中”，确认后删除。

### Excel 导入导出

下载模板：

```text
资产清单 -> 下载模板
```

模板列：

```text
序号、IP地址、状态、掩码、网关、MAC、VLAN、所属设备类型、所属设备位置、用途、责任人、备注
```

导入规则：

- `IP地址` 必填。
- 状态只能是 `在用`、`闲置`、`预留`。
- 掩码可写 `255.255.255.0` 或 `24`。
- 重复 IP 会跳过。
- 序号无需填写，由系统自动生成。

导出清单：

```text
资产清单 -> 导出清单
```

### 网段管理

网段管理用于维护扫描边界和网关/VLAN 信息。

支持操作：

- 新增网段：填写网段名称、CIDR、网关、VLAN、扫描间隔、描述。
- 编辑网段：修改已有网段信息。
- 删除网段：删除前会二次确认；删除网段不会删除已登记资产。

CIDR 示例：

```text
192.168.1.0/24
10.0.0.0/24
172.16.10.0/24
```

### 扫描任务

扫描任务支持两种方式：

- 自定义扫描目标：直接填写单个 IP 或 CIDR 网段。
- 已保存网段：不填写自定义目标时，使用勾选的已保存网段。

自定义目标示例：

```text
192.168.1.100
10.0.0.0/24
```

扫描规则：

- 优先使用 ICMP/PING。
- 禁 Ping 或 Ping 不通时，自动尝试 TCP 端口探测。
- 自定义目标与已保存网段重叠时，只提示警告，不阻止执行。
- 新发现 IP 会按模板字段加入资产清单。
- 在线 IP 默认标记为 `在用 · 陌生`，离线 IP 默认标记为 `闲置 · 陌生`。
- 管理员手动维护任意字段后，会清除陌生标记和待确认 IP 告警；真实冲突不会因为只改管理员状态而被强行清除。

扫描历史支持：

- 勾选单条或多条历史后删除。
- 一键清空全部扫描历史。

### 安全告警

当前告警类型包括：

- 发现待确认 IP
- MAC 绑定异常
- IP 冲突
- 离线设备

处理完成后，可点击“标记已处理”。

## 5. CLI 辅助命令

进入项目目录并激活虚拟环境：

```powershell
cd C:\Users\GU\Documents\beijia
.\.venv\Scripts\Activate.ps1
```

初始化数据库：

```powershell
python -m app.cli init-db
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
python -m app.cli add-asset --ip 192.168.1.50 --mask 255.255.255.0 --status 在用 --gateway 192.168.1.1 --mac 00:25:96:FF:18:42 --vlan "VLAN 10" --device-type 服务器 --location "A栋 3F 机房" --purpose 核心服务 --owner 张三
```

修改资产：

```powershell
python -m app.cli update-asset 7 --status 预留 --notes "维护窗口保留"
python -m app.cli update-asset 7 --mask 24
```

扫描：

```powershell
python -m app.cli scan 192.168.1.100 --mode live
python -m app.cli scan 192.168.1.0/24 --mode live
```

查看扫描历史：

```powershell
python -m app.cli scans
```

导出 Excel：

```powershell
python -m app.cli export-assets --output 资产清单.xlsx
python -m app.cli export-assets --template --output 资产清单导入模板.xlsx
```

清空数据：

```powershell
python -m app.cli clear-data --yes
```

该命令会清空资产、网段、扫描和告警数据，谨慎使用。

## 6. 备份与恢复

### SQLite 备份

停止 Web 服务后复制：

```powershell
Copy-Item .\ipam.db .\backup\ipam-$(Get-Date -Format yyyyMMdd-HHmmss).db
Copy-Item .\.env .\backup\.env.backup
```

恢复时停止 Web 服务，将备份文件复制回项目根目录并命名为 `ipam.db`。

### PostgreSQL Docker 备份

备份：

```powershell
docker compose exec postgres pg_dump -U ipam ipam > ipam_backup.sql
```

恢复前应先确认目标库可以覆盖，再执行：

```powershell
Get-Content .\ipam_backup.sql | docker compose exec -T postgres psql -U ipam ipam
```

## 7. 常见问题

### 端口 8000 被占用

查看占用：

```powershell
netstat -ano | findstr :8000
```

换端口启动：

```powershell
uvicorn app.main:app --reload --port 8001
```

访问：

```text
http://127.0.0.1:8001
```

### 页面还是旧样式

浏览器按 `Ctrl+F5` 强制刷新，或清理浏览器缓存后再访问。

### Excel 导入失败

检查：

- 文件格式是否为 `.xlsx` 或 `.xlsm`。
- 是否包含 `IP地址` 列。
- 状态是否只填写 `在用`、`闲置`、`预留`。
- 掩码格式是否为 `255.255.255.0` 或 `24`。

### 扫描结果少于预期

可能原因：

- 目标主机禁 Ping。
- 目标主机防火墙关闭了 TCP 回退端口。
- 当前网络不允许从本机访问目标网段。
- `MAX_SCAN_HOSTS` 限制了单次扫描地址数。

可在 `.env` 中调整：

```env
SCAN_FALLBACK_PORTS=443,80,22,3389,8080
MAX_SCAN_HOSTS=1024
```

修改后重启服务。

### 登录失败

检查 `.env` 中的账号密码是否被修改：

```powershell
Get-Content .env
```

如果刚修改过 `.env`，需要重启 `uvicorn`。
