# Kylin V10 SP3 服务器部署手册

本文以银河麒麟高级服务器操作系统 V10 SP3 为例，部署网络资产中心。正式环境推荐使用 PostgreSQL，本手册按 PostgreSQL + systemd + Nginx 方式编写。

## 1. 部署目标

推荐部署结构：

```text
浏览器
  -> http://服务器IP/
  -> Nginx :80
  -> Uvicorn :127.0.0.1:8000
  -> FastAPI 应用
  -> PostgreSQL :127.0.0.1:5432
```

建议路径和账号：

```text
项目目录：/opt/network-assets
运行用户：ipam-web
数据库名：ipam
数据库用户：ipam
应用端口：127.0.0.1:8000
对外端口：80
```

## 2. 前置检查

登录服务器后检查系统信息：

```bash
cat /etc/os-release
uname -m
python3 --version || true
dnf --version || yum --version
systemctl --version
```

Kylin V10 SP3 属于 RPM 系服务器发行版。以下命令优先使用 `dnf`，如果服务器只提供 `yum`，可将命令中的 `dnf` 替换为 `yum`。

确认服务器能访问需要扫描的内网网段，并允许服务器向目标网段发起 ICMP/PING 和 TCP 连接。

## 3. 安装系统依赖

刷新软件源：

```bash
sudo dnf makecache
```

安装基础包：

```bash
sudo dnf install -y \
  python3 python3-pip python3-devel \
  gcc git tar gzip openssl \
  iputils \
  postgresql postgresql-server \
  nginx firewalld
```

检查 Python 虚拟环境能力：

```bash
python3 -m venv --help >/dev/null
```

如果提示没有 `venv` 模块，尝试安装：

```bash
sudo dnf install -y python3-virtualenv
```

再次检查：

```bash
python3 -m venv --help >/dev/null
```

如果仍不可用，可用 `virtualenv` 创建环境：

```bash
virtualenv .venv
```

## 4. 准备项目代码

创建目录：

```bash
sudo mkdir -p /opt/network-assets
sudo chown -R $USER:$USER /opt/network-assets
cd /opt/network-assets
```

方式一：从 Git 仓库拉取：

```bash
git clone <你的仓库地址> .
```

方式二：从 Windows 上传当前项目。

在 Windows PowerShell 中执行：

```powershell
scp -r C:\Users\GU\Documents\beijia <服务器用户>@<服务器IP>:/tmp/network-assets
```

在 Kylin 服务器上执行：

```bash
sudo rsync -av /tmp/network-assets/ /opt/network-assets/
sudo chown -R $USER:$USER /opt/network-assets
cd /opt/network-assets
```

不建议上传以下运行时文件：

```text
.venv/
__pycache__/
ipam.db
*.pyc
```

## 5. 创建 Python 虚拟环境

进入项目目录：

```bash
cd /opt/network-assets
```

创建并激活虚拟环境：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

如服务器无法直连 PyPI，可临时使用内网或国内镜像：

```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

离线环境可在一台联网机器上准备依赖包：

```bash
pip download -r requirements.txt -d wheelhouse
```

把 `wheelhouse` 目录上传到服务器后安装：

```bash
source .venv/bin/activate
pip install --no-index --find-links wheelhouse -r requirements.txt
```

## 6. 初始化 PostgreSQL

初始化数据库目录。不同 Kylin 镜像中的 PostgreSQL 包可能略有差异，优先尝试：

```bash
sudo postgresql-setup --initdb
```

如果命令不识别参数，再尝试：

```bash
sudo postgresql-setup initdb
```

如果没有 `postgresql-setup` 命令，使用：

```bash
sudo -u postgres initdb -D /var/lib/pgsql/data
```

启动 PostgreSQL：

```bash
sudo systemctl enable --now postgresql
sudo systemctl status postgresql
```

如果服务名不是 `postgresql`，先查找实际服务名：

```bash
systemctl list-unit-files | grep -i postgres
```

然后把后续命令中的 `postgresql` 替换为实际服务名，例如 `postgresql-13`。

创建数据库和账号：

```bash
sudo -u postgres psql
```

进入 PostgreSQL 后执行：

```sql
CREATE USER ipam WITH PASSWORD '请替换为数据库强密码';
CREATE DATABASE ipam OWNER ipam;
GRANT ALL PRIVILEGES ON DATABASE ipam TO ipam;
\c ipam
GRANT ALL ON SCHEMA public TO ipam;
\q
```

测试数据库连接：

```bash
psql "postgresql://ipam:请替换为数据库强密码@127.0.0.1:5432/ipam" -c "select 1;"
```

如果提示密码认证失败，检查 `/var/lib/pgsql/data/pg_hba.conf`，确认本机 TCP 连接允许密码认证：

```text
host    all    all    127.0.0.1/32    scram-sha-256
host    all    all    ::1/128         scram-sha-256
```

旧版 PostgreSQL 也可以使用 `md5`。修改后重载：

```bash
sudo systemctl reload postgresql
```

## 7. 配置应用环境变量

生成登录签名密钥：

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

创建 `.env`：

```bash
cd /opt/network-assets
cp .env.example .env
vi .env
```

推荐内容：

```env
APP_NAME=网络资产中心
AUTH_USERNAME=admin
AUTH_PASSWORD=请替换为管理员强密码
AUTH_SECRET=请替换为上一步生成的随机字符串
DATABASE_URL=postgresql+psycopg://ipam:请替换为数据库强密码@127.0.0.1:5432/ipam
SCAN_FALLBACK_PORTS=443,80,22,3389
MAX_SCAN_HOSTS=512
```

如果数据库密码包含 `@`、`#`、`:`、`/` 等特殊字符，建议改用不含特殊字符的强密码，或对密码进行 URL 编码后再写入 `DATABASE_URL`。

限制配置文件权限：

```bash
chmod 600 /opt/network-assets/.env
```

## 8. 创建运行用户并初始化表

创建应用运行用户：

```bash
sudo useradd --system --home-dir /opt/network-assets --shell /sbin/nologin ipam-web || true
sudo chown -R ipam-web:ipam-web /opt/network-assets
```

初始化数据库表：

```bash
sudo -u ipam-web /bin/bash -lc 'cd /opt/network-assets && source .venv/bin/activate && python -m app.cli init-db'
```

检查统计命令是否正常：

```bash
sudo -u ipam-web /bin/bash -lc 'cd /opt/network-assets && source .venv/bin/activate && python -m app.cli summary'
```

## 9. 手动启动测试

先用前台方式启动一次：

```bash
sudo -u ipam-web /bin/bash -lc 'cd /opt/network-assets && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000'
```

另开一个 SSH 窗口测试：

```bash
curl http://127.0.0.1:8000/api/auth/me
curl -I http://127.0.0.1:8000/
```

预期：

```text
{"authenticated":false,"username":""}
HTTP/1.1 200 OK
```

确认正常后，在前台启动窗口按 `Ctrl+C` 停止。

## 10. 配置 systemd 服务

创建服务文件：

```bash
sudo vi /etc/systemd/system/network-assets.service
```

写入：

```ini
[Unit]
Description=Network Assets Center
After=network.target postgresql.service
Wants=postgresql.service

[Service]
Type=simple
User=ipam-web
Group=ipam-web
WorkingDirectory=/opt/network-assets
EnvironmentFile=/opt/network-assets/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/network-assets/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
```

启动服务：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now network-assets
sudo systemctl status network-assets
```

查看日志：

```bash
sudo journalctl -u network-assets -f
```

## 11. 配置 Nginx 反向代理

Kylin/RPM 系通常使用 `/etc/nginx/conf.d/` 放置站点配置：

```bash
sudo mkdir -p /etc/nginx/conf.d
sudo vi /etc/nginx/conf.d/network-assets.conf
```

写入：

```nginx
server {
    listen 80;
    server_name _;

    client_max_body_size 20m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

检查并启动 Nginx：

```bash
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl reload nginx
```

如果服务器启用了 SELinux 且 Nginx 无法代理到 127.0.0.1:8000，检查：

```bash
getenforce 2>/dev/null || true
```

若返回 `Enforcing`，执行：

```bash
sudo setsebool -P httpd_can_network_connect 1
```

## 12. 配置防火墙

启用并放行 HTTP：

```bash
sudo systemctl enable --now firewalld
sudo firewall-cmd --add-service=http --permanent
sudo firewall-cmd --reload
sudo firewall-cmd --list-all
```

如果暂时不使用 Nginx，而是直接暴露 8000 端口，需要放行：

```bash
sudo firewall-cmd --add-port=8000/tcp --permanent
sudo firewall-cmd --reload
```

正式环境建议只开放 80 或 443，不直接开放 8000。

## 13. 浏览器访问和验收

在内网浏览器访问：

```text
http://服务器IP/
```

使用 `.env` 中配置的账号密码登录。

建议验收流程：

1. 登录系统。
2. 打开资源总览，确认页面正常加载。
3. 打开资产清单，新增一条测试资产。
4. 打开网段管理，新增一个测试网段。
5. 打开扫描任务，扫描单个 IP，例如 `127.0.0.1` 或内网测试主机。
6. 回到资产清单，确认扫描发现的新 IP 可入库；在线默认在用，离线默认闲置，并先标记为陌生待确认。
7. 下载资产清单模板和导出清单。
8. 查看 systemd 日志无持续报错。

## 14. 生产安全建议

必须修改：

- `AUTH_PASSWORD`
- `AUTH_SECRET`
- PostgreSQL 用户密码

建议限制访问：

- 仅允许内网管理网段访问 Nginx。
- 不把服务直接暴露到公网。
- 定期备份 PostgreSQL。
- 为服务器设置 NTP 时间同步。
- 将服务器出站扫描范围限制在授权内网范围内。

如要限制 Nginx 访问来源，可在 `server` 或 `location` 中增加：

```nginx
allow 192.168.0.0/16;
allow 10.0.0.0/8;
deny all;
```

修改后执行：

```bash
sudo nginx -t
sudo systemctl reload nginx
```

## 15. 备份与恢复

创建备份目录：

```bash
sudo mkdir -p /backup/network-assets
sudo chown ipam-web:ipam-web /backup/network-assets
```

备份数据库：

```bash
export PGPASSWORD='请替换为数据库强密码'
pg_dump -h 127.0.0.1 -U ipam -Fc ipam > /backup/network-assets/ipam_$(date +%F_%H%M%S).dump
unset PGPASSWORD
```

备份配置：

```bash
sudo cp /opt/network-assets/.env /backup/network-assets/env_$(date +%F_%H%M%S).backup
sudo cp /etc/systemd/system/network-assets.service /backup/network-assets/network-assets.service.backup
sudo cp /etc/nginx/conf.d/network-assets.conf /backup/network-assets/network-assets.nginx.backup
```

恢复数据库示例：

```bash
sudo systemctl stop network-assets
export PGPASSWORD='请替换为数据库强密码'
pg_restore -h 127.0.0.1 -U ipam -d ipam --clean --if-exists /backup/network-assets/备份文件.dump
unset PGPASSWORD
sudo systemctl start network-assets
```

恢复前请确认备份文件和目标环境匹配。

## 16. 升级流程

升级前备份数据库和 `.env`。

停止服务：

```bash
sudo systemctl stop network-assets
```

更新代码：

```bash
cd /opt/network-assets
sudo -u ipam-web git pull
```

如果不是 Git 部署，上传新代码后保持 `.env` 不被覆盖。

更新依赖：

```bash
sudo -u ipam-web /bin/bash -lc 'cd /opt/network-assets && source .venv/bin/activate && pip install -r requirements.txt'
```

补齐数据库结构：

```bash
sudo -u ipam-web /bin/bash -lc 'cd /opt/network-assets && source .venv/bin/activate && python -m app.cli init-db'
```

启动服务：

```bash
sudo systemctl start network-assets
sudo systemctl status network-assets
```

## 17. 常见问题

### 服务启动失败

查看状态和日志：

```bash
sudo systemctl status network-assets
sudo journalctl -u network-assets -n 100 --no-pager
```

重点检查：

- `/opt/network-assets/.env` 是否存在。
- `DATABASE_URL` 是否正确。
- PostgreSQL 是否已启动。
- 虚拟环境依赖是否安装完成。
- 项目目录权限是否属于 `ipam-web`。

### 数据库连接失败

检查 PostgreSQL：

```bash
sudo systemctl status postgresql
ss -lntp | grep 5432
psql "postgresql://ipam:数据库密码@127.0.0.1:5432/ipam" -c "select 1;"
```

如本机 TCP 密码认证失败，检查 `pg_hba.conf` 后重载 PostgreSQL。

### Nginx 访问 502

检查应用端口：

```bash
curl -I http://127.0.0.1:8000/
sudo systemctl status network-assets
```

检查 Nginx 日志：

```bash
sudo tail -n 100 /var/log/nginx/error.log
```

### 页面仍是旧样式

浏览器强制刷新，或清理缓存后访问。

同时确认 HTML 已加载新静态资源版本：

```bash
curl -s http://127.0.0.1:8000/ | grep session-menu
```

### 扫描不到主机

检查：

- 服务器能否路由到目标网段。
- 目标主机是否禁 Ping。
- 目标主机防火墙是否关闭 TCP 回退端口。
- `.env` 中 `SCAN_FALLBACK_PORTS` 是否包含常用开放端口。
- `.env` 中 `MAX_SCAN_HOSTS` 是否过小。

测试连通性：

```bash
ping -c 1 目标IP
nc -vz 目标IP 443
nc -vz 目标IP 80
```

如果没有 `nc`：

```bash
sudo dnf install -y nmap-ncat
```

### 中文文件名或导出乱码

确认服务器使用 UTF-8：

```bash
locale
localectl status
```

必要时设置：

```bash
sudo localectl set-locale LANG=zh_CN.UTF-8
```

重新登录 SSH 后再测试导出。

## 18. 运维命令速查

应用服务：

```bash
sudo systemctl start network-assets
sudo systemctl stop network-assets
sudo systemctl restart network-assets
sudo systemctl status network-assets
sudo journalctl -u network-assets -f
```

Nginx：

```bash
sudo nginx -t
sudo systemctl reload nginx
sudo systemctl status nginx
```

PostgreSQL：

```bash
sudo systemctl status postgresql
sudo -u postgres psql
```

CLI：

```bash
sudo -u ipam-web /bin/bash -lc 'cd /opt/network-assets && source .venv/bin/activate && python -m app.cli summary'
sudo -u ipam-web /bin/bash -lc 'cd /opt/network-assets && source .venv/bin/activate && python -m app.cli assets --sort ip'
sudo -u ipam-web /bin/bash -lc 'cd /opt/network-assets && source .venv/bin/activate && python -m app.cli scan 192.168.1.100 --mode live'
```

## 19. 参考依据

- Kylin V10 SP3 官方产品信息：https://www.css.com.cn/css/product?id=3be506d95f4e43d39c8845d5f9152d41
- openEuler DNF 软件包管理文档：https://docs.openeuler.org/en/docs/24.03_LTS/docs/Administration/using-dnf-to-manage-software-packages.html
- openEuler PostgreSQL 安装与运行文档：https://docs.openeuler.org/en/docs/20.03_LTS/docs/Administration/setting-up-the-database-server.html
- openEuler systemd 服务管理文档：https://docs.openeuler.org/en/docs/21.03/docs/Administration/service-management.html
- openEuler Nginx/firewall 相关部署示例：https://docs.openeuler.org/en/docs/25.09/server/administration/administrator/configuring_the_repo_server.html

Kylin 实际镜像可能因单位内网源而存在包名差异，遇到差异时优先以当前服务器的软件源为准。
