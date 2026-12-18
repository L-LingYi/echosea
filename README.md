# 回声海 EchoSea

**一个会决定什么时候接话、什么时候安静的开源 QQ 群聊机器人。** 支持 OneBot v11、长期记忆、人物画像和可自托管的 Web 控制台。

[English](README.en.md) · [本地演示](#先看演示) · [连接真实网关](deploy/CUTOVER.md) · [控制台指南](docs/console.md) · [MIT](LICENSE)

![EchoSea 控制台展示频道状态、社交电量和群聊回复决策](docs/images/pulse.png)

群友在商量谁带咖啡，EchoSea 可以保持沉默。有人晒出洗好的胶片，它可以贴一个表情。直到有人问「回声，猜猜我们这次拍到了什么？」，它才接上之前聊过的海上月亮。

打开「实时脉搏」，可以按发言、沉默、轻互动和复盘筛选这些记录。图中人物、频道、消息和指标均为虚构的演示数据。

## 先看演示

有 Node.js 20+ 和 npm 就能试。无需 QQ、Python、数据库或模型密钥。

```bash
git clone https://github.com/L-LingYi/echosea.git
cd echosea/web
npm ci
npm run demo
```

打开 [本地演示](http://127.0.0.1:4178)，输入 `demo` 解锁。试着切换频道、只看沉默记录，再到「羁绊」打开小满的档案。演示固定使用本机样例，配置和写入已禁用。按 Ctrl+C 退出。

## 从一段群聊到一条记忆

| 你想了解的事 | 在哪里看 |
| --- | --- |
| 为什么这句没回复？ | **脉搏**记录触发消息、决策和输出。作息、频道情绪、社交电量、禁言状态都会影响行为。 |
| 还记得谁说过什么吗？ | **羁绊**按人物查看别名、近期关注、画像证据和带来源的记忆，可以修改档案或删除记忆。 |
| 表情包怎么选？ | **图库**支持按情绪标签和语境找图、置顶和移除。识图需要相应的模型能力。 |
| 一段时间后有什么变化？ | **蜕变**展示人设提案、群梗和见闻。可以查看提案依据，选择批准、修改或驳回。 |
| 想换模型或调整主动发言？ | **配置**管理人设、供应商、模型分工、语音、搜索和主动冒泡。 |

![EchoSea 羁绊图谱，左侧选择熟人，右侧查看画像和编辑资料](docs/images/people.png)

## 接入自己的 QQ

1. 准备兼容 OneBot v11 的 HTTP 和正向 WebSocket 服务、模型接口以及独立的数据存储。持久化部署参考 PostgreSQL 17 + pgvector、Redis 7。
2. 在项目根目录复制 `.env.example` 为 `.env`，替换占位符。首次接入建议设置 `ECHOSEA_SHADOW_MODE=true` 观察消息，手动审核人设提案可设置 `ECHOSEA_AUTO_APPROVE_PROPOSALS=false`。
3. 按[部署指南](deploy/CUTOVER.md)选择 Docker Compose 或 Python 3.11+。仓库的 Compose 模板依赖已有外部网络，启动前需要调整。
4. 在 [本机控制台](http://127.0.0.1:8093) 输入自己的 `ECHOSEA_UI_TOKEN`。确认网关在线、思维流收到测试消息，再决定是否关闭静音。

**数据边界**　记忆可以跨频道检索，来源标签和表达提示会影响回复，但不提供群与私聊之间的硬隔离。启用模型、搜索或语音服务前，请确认参与者知情，核对发送给供应商的内容。不要公开控制台、真实档案、日志或密钥。

## 开发与贡献

后端使用 Python、Starlette 和 SSE，控制台使用 React、TypeScript、Vite 和 Tailwind CSS。

```bash
# 在仓库根目录、已激活的 Python 虚拟环境中运行
python -m pip install -e ".[runtime,dev]"
python -m pytest -q
cd web
npm ci
npm run build
```

- [控制台与排障](docs/console.md) · [部署与回退](deploy/CUTOVER.md) · [提示词说明](config/prompts/README.md)
- [认知与对话](src/echosea/cognition) · [运行时与 API](src/echosea/app) · [存储与协议适配](src/echosea/infra) · [历史设计决议](docs/stage2_decisions.md)
- [提交问题](https://github.com/L-LingYi/echosea/issues)时请附上复现步骤、浏览器和版本。慢请求只需提供接口路径、状态码和耗时，去掉查询参数、密钥及真实聊天内容。
