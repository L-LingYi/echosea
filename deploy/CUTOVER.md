# 部署与版本切换

[回到项目首页](../README.md) · [控制台与排障](../docs/console.md)

只想看界面时，先运行[本地演示](../README.md#先看演示)。下面的步骤会连接真实服务。除特别说明外，命令在仓库根目录执行。

## 1. 准备环境

- 网关需要支持 OneBot v11 的 HTTP 动作调用和正向 WebSocket 事件。复用 SnowLuma 时保留现有网关和登录态。
- 持久化部署请准备 PostgreSQL 17、pgvector、pgcrypto 和 Redis。首次切换使用独立数据库、Redis DB 和键前缀。未设置 PG DSN 时程序使用内存存储，重启后数据会丢失。
- 升级已有 v3 实例前，备份数据库、配置、`.env`、表情目录和旧镜像，记录当前提交。先在隔离环境核对恢复流程。

新建数据库时，以有权限的用户在 PostgreSQL 执行以下命令。已有库跳过建库步骤。

```sql
CREATE DATABASE echosea_v3;
```

连接到新库 `echosea_v3` 后启用扩展，确保应用账号可执行建表迁移。

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
```

启动时程序按文件名顺序应用 [migrations](migrations) 内的 SQL。切换旧版时请保留旧库，独立新库不会自动带入旧聊天。

## 2. 配置服务

首次安装复制 [环境模板](../.env.example)。已有 `.env` 时保留原文件，逐项核对差异。

| 参数 | 说明 |
| --- | --- |
| `ECHOSEA_OPENAI_BASE_URL`、`ECHOSEA_OPENAI_API_KEY` | 对照 [models.yaml](../config/models.yaml) 确认实际供应商、模型名及所需的环境变量 |
| `ECHOSEA_V3_PG_DSN`、`ECHOSEA_V3_REDIS_URL`、`ECHOSEA_V3_REDIS_DB` | 指向独立库，Redis URL 路径与 DB 编号保持一致 |
| `SNOWLUM_HTTP_URL`、`SNOWLUM_WS_URL`、`SNOWLUM_ACCESS_TOKEN` | 网关 HTTP、WebSocket 和访问令牌。若 HTTP 另有鉴权，可设置 `SNOWLUM_HTTP_ACCESS_TOKEN` |
| `ECHOSEA_UI_TOKEN` | 使用自己的长随机字符串，替换示例值。未配置时控制台 API 拒绝访问 |
| `ECHOSEA_SHADOW_MODE=true` | 初次观察时开启静音，仍可能调用模型并写入记忆 |
| `ECHOSEA_AUTO_APPROVE_PROPOSALS=false` | 若希望手动审批人设变化，显式关闭自动通过 |
| `ECHOSEA_QZONE_ENABLED=false`、`ECHOSEA_PROACTIVE_BUBBLE_ENABLED=false` | 初次测试先关闭空间互动和主动冒泡 |

人设、称呼及锚点由 `models.yaml` 的 `persona` 段提供。熟人预导入可参考 [identities.yaml](../config/identities.yaml)。真实档案放在单独的私有文件，通过 `ECHOSEA_IDENTITIES_YAML` 指向它。使用容器时需挂载对应文件并填写容器内路径。不要提交真实身份信息。

## 3. 选择启动方式

### Docker Compose

[编排模板](docker-compose.yml) 只创建 EchoSea 服务，构建时会打包控制台。模板引用了三个现有网络，先用 `docker network ls` 核对并按实际环境修改网络名称和服务挂载。容器里的 `127.0.0.1` 指向容器自身，数据库、缓存和网关地址要换成容器可访问的地址。

```bash
docker compose -f deploy/docker-compose.yml config --quiet
docker compose -f deploy/docker-compose.yml build
```

切换已有机器人时，构建完成后先停旧版**后端**，确保只有一个实例负责回复。保留协议端，再启动新服务。

```bash
docker compose -f deploy/docker-compose.yml up -d
docker compose -f deploy/docker-compose.yml ps
```

### Python 或 systemd

需要 Python 3.11+、Node.js 20+ 和 npm。以 Linux 为例，在项目根目录执行以下命令。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install ".[runtime]"
npm --prefix web ci
npm --prefix web run build
```

直接运行前请把配置注入进程环境。`RuntimeConfig.load()` 从环境读取变量，单独放置 `.env` 不会自动加载。已注入时可运行 `.venv/bin/python -m echosea.app.main`。

使用 [systemd 模板](echosea-v3.service) 时核对 `WorkingDirectory`、`EnvironmentFile` 和 `ExecStart`。模板默认使用 `/opt/echosea-v3`。确认服务账号可读写配置与数据目录，并确保旧后端已停止。

```bash
sudo cp deploy/echosea-v3.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now echosea-v3
journalctl -u echosea-v3 -f
```

## 4. 验证与回退

1. 在服务器本机运行 `curl -fsS http://127.0.0.1:8093/health`。检查 `status`、`ws_connected` 和 `shadow_mode`。健康接口无需登录，返回值可能含频道信息。
2. 远程查看可在自己的电脑建立 SSH 转发，运行 `ssh -N -L 8093:127.0.0.1:8093 user@server`。将账号和主机换成自己的值。保持端口仅供受信任用户访问。
3. 打开 [控制台](http://127.0.0.1:8093)，在授权测试频道验证事件、记忆来源和静音状态。确认后再开启对外回复。控制台即时开关和下次启动采用的环境配置需要分别核对。
4. 如需回退，先停新后端，恢复旧版本和对应配置，再启动旧后端。旧版使用独立库时切回旧连接。若升级了同一数据库，先核对迁移兼容性，必要时从备份恢复到独立库后再切换。确认测试频道只收到一次回复。
