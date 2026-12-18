# EchoSea v3 阶段 2 架构决议备忘

> 本文保留阶段 2 的设计背景和当时规划。当前部署以[部署指南](../deploy/CUTOVER.md)为准，界面操作见[控制台指南](console.md)。跨频道来源标注不会阻止检索。

## 1. 记忆互通与社交分寸感（取代跨群硬隔离）
- **检索不设硬墙**：PostgreSQL 记忆召回允许跨群聊与私聊互通，保证小呆呆是完整连贯的个体，而非多窗口失忆分身。
- **强制显式来源标注**：`context_formatter.py` 拼装记忆时，每条记录必须标注出处（`[来源：本群]`、`[来源：与 01 的私聊]`、`[来源：其他群]`）。
- **潜意识与主表达分寸感**：在 `subconscious.md` 与 `speaker.md` 中加入常识性边界——私聊里的脆弱情绪、抱怨他人、明确交代保密的事只记在心里影响态度和关心方式，不当众抖落；无伤大雅的跨场景联系可自然衔接、调侃或偶尔卖关子。
- **唯一入库硬过滤**：仅在消息持久化前，对字面敏感凭据（密码、手机号、验证码、API Key 等）做正则脱敏，不拦截日常情感与记忆。

## 2. 阶段 2 基础设施交付范围
1. PostgreSQL 17 + `pgvector` 存储实现（替换 `InMemoryStorage`）与入库凭据脱敏器。
2. Redis 短期感官缓冲、频道状态热缓存与 Barge-in 打断锁。
3. 协议无关的薄 Adapter 插件（SnowLuma、OneBot v11/v12、Discord/Telegram 预留）。
4. 真实 `WebSensePort`（搜索引擎 API + RSS/热榜）与多模态 `media` 通道（`seed-icl-2.0` 语音复刻 TTS / STT / 识图）。
5. 真实群聊“影子只读模式（Shadow Mode）”观察验证 + Docker Compose 与 Linux `systemd` 双部署模板。
