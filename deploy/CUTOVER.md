# EchoSea v3 停旧启新切换清单

原则：**保持现有 `snowluma` 容器在线不动登录态**，停掉旧版 v2.6.1 后端，v3 使用独立 `echosea_v3` 库与 Redis DB 3（`es3:` 前缀）干净接管。

### 1. 停掉旧版 v2.6.1 后端（不动 SnowLuma）
```bash
# 查看旧版后端容器名（切勿 stop snowluma）
docker ps --format "table {{.Names}}\t{{.Image}}\t{{.Status}}"
docker stop <旧版v2.6.1后端容器名>
```

### 2. 在现有 PG17 实例中建独立新库 `echosea_v3`
```bash
# 假设现有 PG 容器名为 postgres（按实际容器名与用户替换）
docker exec -it <pg容器名> psql -U postgres -c "CREATE DATABASE echosea_v3;"
docker exec -it <pg容器名> psql -U postgres -d echosea_v3 -c "CREATE EXTENSION IF NOT EXISTS vector;"
```
> 表结构迁移 `deploy/migrations/001_init.sql` 会在 v3 首次启动时自动幂等执行，无需手动导入。

### 3. 填写 `.env` 与 `config/identities.yaml`
```bash
cp .env.example .env
# 填入 ECHOSEA_OPENAI_API_KEY、ECHOSEA_V3_PG_DSN、SNOWLUM_HTTP_URL / SNOWLUM_WS_URL 等
vim .env

# 填入 3~5 个最熟群友的 QQ 号与外号（替换 REPLACE_WITH_* 占位符），启动时自动幂等写入
vim config/identities.yaml
```

### 4. 启动 v3 并观测“脑内活动”
```bash
docker compose -f deploy/docker-compose.yml up -d --build

# 1) 检查健康状态与 WS 连接（确认 ws_connected=true）
curl -s http://127.0.0.1:8093/health | python3 -m json.tool

# 2) 实时观看潜意识独白、决策理由、发出的气泡与反馈复盘
docker logs -f echosea-v3
```

### 可选：直接用 `systemd` 部署（不用 Docker）
```bash
python3 -m venv .venv && .venv/bin/pip install ".[runtime]"
sudo cp deploy/echosea-v3.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now echosea-v3
journalctl -u echosea-v3 -f
```
