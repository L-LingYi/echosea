# 回声海 EchoSea v3

> 一个有主体性、生理节律、社交边界与夜间做梦记忆演化的数字伴生体  
> Continuous cognitive AI companion with circadian rhythms, social boundaries, and Dreamer memory evolution.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)

EchoSea v3 是一套面向即时通讯场景（默认通过 OneBot v11 / SnowLuma 接入 QQ）的持续认知型伴生体引擎。它不是问答客服，也不是逢句必回的群聊主持人，而是通过**潜意识直觉流、生理节律状态机、跨频道身份图谱与夜间做梦巩固**，在真实群聊与私聊中保持克制、自然、有边界感的长期陪伴。

---

## 核心特性

- **四脑区模型路由（`config/models.yaml`）**
  - **潜意识（`subconscious`）**：快速默读上下文、判断话语指向、更新内心独白，并决定 `silent` / `react_emoji` / `poke_back` / `send_sticker` / `speak` 或后台静默查梗（`curiosity_query`）。
  - **主表达（`main`）**：自然大白话短气泡输出，支持打字停顿与 Barge-in 打断、防短时复读与高光语感召回。
  - **夜间做梦（`dream`）**：离线巩固当日对话为带原文证据锚点的情景记忆（`episodic_memories`）、延续念头（`lingering_thoughts`）并衰减清理过时群梗。
  - **多模态与检索（`vision` / `embedding` / `media`）**：按需看图与表情包入库、1024 维向量记忆检索（`pgvector`）、情感语音点缀（Volcengine `seed-icl-2.0`）、双路静默查梗（Tavily + DeepSeek Search）与空闲看世界冲浪。
- **具身生理节律与社交节奏**
  - 全局精力随本地生物钟自然波动，涵盖凌晨熬夜犯困（`01:00–04:59`）、大清早低精力起床气（`05:00–09:30`）与隔夜熬夜慢恢复（`09:30–11:30`）。
  - 区分“被直接叫到”与“主动旁观插嘴”的热聊窗口，保留群内 `@他人` 语义，避免双人互聊时高频插嘴抢答。
- **跨频道记忆与社交边界**
  - PostgreSQL + `pgvector` 支持跨群/私聊统一记忆召回，并强制标注来源（`[来源：本群]` / `[来源：私聊]`），严守私聊保密边界；对未建档陌生人的免费打工请求保持拒绝边界。
  - 入库前自动对凭据、密钥、手机号等敏感信息做正则脱敏。
- **移动端优先 Web 控制台（`web/`）**
  - 内置只读观测与配置中心（状态总览、记忆与身份图谱、模型与行为热重载、安全凭据掩码）。

---

## 仓库结构

```text
├── config/
│   ├── models.yaml         # 四脑区路由、多供应商、Embedding、看世界源与风控配置
│   ├── persona.yaml        # 默认人格、生物钟与性格基线
│   ├── identities.yaml     # 熟人档案预导入模板（部署前请替换为真实配置）
│   └── prompts/            # subconscious / speaker / dreamer / feedback 等核心提示词
├── src/echosea/
│   ├── app/                # Runtime 调度、控制台 API、热重载配置存储
│   ├── cognition/          # 潜意识、主表达、做梦巩固、反馈观察、身份解析、世界感知
│   ├── domain/             # 事件、状态机、弹性约束、记忆模型与后置过滤器
│   ├── infra/              # PostgreSQL/pgvector、Redis、Router、Embedding、Web/Media 客户端、OneBot v11 / SnowLuma 适配器
│   └── cli/                # 交互式与回放调试入口
├── web/                    # React + Vite + Tailwind CSS 控制台前端
├── deploy/
│   ├── docker-compose.yml  # 生产容器编排模板（默认仅绑定 127.0.0.1:8093）
│   ├── echosea-v3.service  # Linux systemd 服务模板
│   ├── migrations/         # PostgreSQL 幂等建表迁移（启动自动执行）
│   └── CUTOVER.md          # 独立库切换与运维清单
├── tests/                  # Pytest 异步单测套件
└── .env.example            # 环境变量模板
```

---

## 快速开始

### 1. 环境准备

- Python 3.11+
- PostgreSQL 17（启用 `vector` 扩展，用于 1024 维 `pgvector` 检索）
- Redis 7（用于感官缓冲、频道状态热缓存与 Barge-in 打断锁）
- 任意兼容 OneBot v11 的协议端（如 SnowLuma / NapCat）

### 2. 配置环境变量与熟人模板

```bash
cp .env.example .env
# 编辑 .env，填入模型 API Key、PostgreSQL DSN、Redis URL、OneBot WS/HTTP 地址及控制台 UI Token
```

按需编辑 `config/identities.yaml`（替换 `REPLACE_WITH_QQ_*` 占位符）与 `config/models.yaml`。

### 3. 本地安装与测试

```bash
# 安装运行与开发依赖
pip install -e ".[runtime,dev]"

# 运行单元测试
pytest -q
```

### 4. 启动服务

**方式 A：Docker Compose（推荐）**

```bash
docker compose -f deploy/docker-compose.yml up -d --build
curl -s http://127.0.0.1:8093/health
```

**方式 B：直接本地运行或 systemd**

```bash
python -m echosea.app.main
```

详细生产部署与独立库迁移步骤参见 [`deploy/CUTOVER.md`](deploy/CUTOVER.md)。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
