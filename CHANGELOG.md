# 更新日志（Changelog）

## v2.6.3 (2026-12-08)

### 安全与访问控制修复
- **彻底修复群白名单主动发信越界漏洞与统一出站 ACL 兜底 (`access_control.py`, `proactive_service.py`, `social_action_service.py`, `snowluma_adapter.py`, `main.py`)**：
  - 新增 `check_outbound_access()`，在主动冷群暖场（`run_cold_group_bubbles`）、定时回访（`run_due_followups`）、每日热点速览（`_resolve_digest_target_groups`）及社交动作（撤回轻调侃 `maybe_tease_group_recall`、`send_poke`、活跃群发现 `list_known_active_groups`）中严格校验群/私聊访问控制，并在日志清晰输出跳过原因。
  - 在 `SnowLumaAdapter` 统一出站入口（`send_message` / `send_group_ping` / `send_voice` / `send_sticker`）加装出站 ACL 兜底防线，防止任何历史 `chat_messages` 非白名单群号被误发消息，同时保留 `exempt_admin_qq` 与管理员系统告警通道（`bypass_acl=True`）不受影响。

### 新增与优化
- **TTS 多语言/方言能力主动发现与不支持语种自然拒答 (`tts_service.py`, `model_hub.py`, `api/providers.py`, `prompt_builder.py`, `brain_service.py`, `web/src/pages/config/ModelsPage.tsx`)**：
  - 新增规范化语种/方言能力表与主动探测机制：`probe_provider` 对提供 `/voices`、`/capabilities` 或 `X-TTS-Supported-Languages` 响应头的 TTS 网关自动拉取并缓存支持语种（`language_capability_source="api"`）；对无公开语种查询接口的 `doubao_tts` 按火山引擎官方文档（`6561/1598757`）回退至准确保守默认（如 `seed-icl-2.0` 默认 `["zh-CN", "en"]`，不支持方言及其他外语跨语种合成），并支持管理员在 WebUI「模型路由控制中心」查看、快捷增删与手动覆写（手动配置优先于探测与默认）。
  - 运行时识别粤语/四川话/东北话/上海话/闽南语及日/韩/法/德/俄/西/阿/泰/藏/维吾尔语/自定义语种的开口说/念/唱/语音请求：支持语种正常合成语音；不支持语种跳过 TTS 合成并注入 `[语音语种能力限制]`，由小呆呆以符合人设的自然大白话纯文字坦白不会说，避免普通话硬念翻车语音。
- **回归测试**：新增 `tests/test_v2_6_3_whitelist_and_tts_lang.py`（9 项回归用例，全量 264 项后端单测与前端构建通过）。

## v2.6.2 (2026-12-08)

### 新增与适配
- **DeepSeek 官方 Search API 原生适配 (`web_perception_service.py`, `model_hub.py`, `web/src/pages/config/ModelsPage.tsx`, `web/src/lib/utils.ts`)**：新增 `deepseek_search` 协议适配 `POST /v1/tools/search`（自动路径规范化、解析 `results[].summary/title/url/date/site_name`、支持 `extra_config.max_results` 与超时回退），补齐 `web_search` 槽位测活（`probe_provider`）与预设模型发现（`discover_models`），并同步更新前端模型控制中心配置入口与静态产物。

### 修复与优化
- **联网搜索结果防 `cancelled_stale` 误取消与耗时收敛 (`brain_service.py`, `brain_delivery.py`, `search_orchestrator.py`)**：纯 QQ 表情不再递增群内生成代次；对已发送过渡气泡或执行过搜索的承诺回复以及 `direct_pass` 首条气泡禁用代次静默丢弃（期间有插话时自动引用原消息回复）；单会话 `web_search` 限次去重（最多 2 次）并对汇总阶段关闭思考模式。
- **方言台词复述语音触发、贯口识别与粤语跨时段隔离 (`tts_service.py`, `prompt_builder.py`)**：精准识别「用粤语说 xxx / 粤语，xxx」台词复述指令并稳定走 `answer_voice` 与方言口音指令；为「来一段报菜名」等贯口/段子点播注入表演指令；自动折叠超过 45 分钟的历史粤语消息并重置普通话语境，避免跨时段串味。
- **认真提问就事论事与冷场无指代 `soft_entry` 静默保护 (`prompt_builder.py`, `gatekeeper.py`, `brain_service.py`, `model_hub.py`)**：将具体故障/原因提问（「为什么没图/报错」等）从情感推拉模式剥离，路由至就事论事解答模式；在冷场群提高「不到啊」等孤立极短残句准入门槛，并支持 `soft_entry` 主脑输出 `[SILENT]` 或拦截「没跟上你在接哪句」类尴尬插话。
- **短时连续互动直球情感句接住机制 (`brain_delivery.py`, `gatekeeper.py`, `model_hub.py`)**：群聊文本/语音回复发出后同步刷新发言人个人注意力窗口；对近期刚互动且未被第三方打断的强第二人称承接/情感句（「因为我想你了」）适度放宽阈值并归属 `bot`，同时保持 `other_user` 严格静默。
- **主动暖群跨群去重与人设边界 (`proactive_service.py`)**：为 `run_cold_group_bubbles` 增加 48 小时跨群/本群历史主题轮换与 2-gram 查重，禁止「怕冷冻手/伸不出被窝或兜里/睡觉」等拟人生理套话，违规或撞词时自动改写重试。
- **回归测试**：新增 `tests/test_v2_6_2_bot_fixes_and_deepseek_search.py`（10 项回归用例，全量 255 项单测通过）。

## v2.6.1 (2026-12-08)

### 修复与优化
- **`@他人` 上下文可见性修复 (`memory_service.py`, `prompt_builder.py`)**：在 L1 历史记录与当前发言回合显式还原 `mentioned_qqs` 对应的群名片/昵称标记（如 `[@了 @蓝豆(QQ:1983133592)]` / `[本句@了: ...]`），修复「`@某人 这个叫蓝豆`」或空文字双 `@` 导致主脑看不见被艾特对象而盲问的问题。
- **群友外号指认实时学习 (`brain_service.py`)**：新增 `_learn_explicit_mentioned_alias`，在同群单人 `@` 出现「这个叫XX / 外号叫XX」等明确指认句式时即时写入 `known_names` 与空缺的 `preferred_address`（带停用词与纯数字防误触过滤）。
- **同群活跃成员自主 `@` 与戳一戳 (`social_action_service.py`, `prompt_builder.py`)**：允许在当前群聊对 30 分钟内活跃发言成员直接调用 `ping_group_member` 或 `send_poke` 进行自然逗趣互动（仍受弹性冷却与每小时上限约束，跨群与夜间静默代喊维持 HITL 审批），并去除工具不识人时的「查库腔」提示。

## v2.6.0 (2026-12-08)

### 新增
- **ACT-R 间隔重现记忆激活 (`db/migrations_v2_6.sql`, `models/db.py`, `memory_service.py`)**：为 `memory_episodes` 新增 `recall_timestamps` 字段，每次有效召回强化记录时间戳（保留最近 16 次）；用 ACT-R 基线激活公式 \(\ln(\sum t_j^{-d})\) 映射到 \((0,1)\) 取代简单指数近因度，并参与 30 天低激活普通过往归档判定。
- **Beta-Bernoulli 自适应插话调参 (`reflection_service.py`)**：将 7 日群聊 `soft_entry` 反馈（`engaged` / `cold_drop` / `rejected`）映射为 Beta 后验均值 \(p_{\text{mean}} = (2 + \text{engaged}) / (4 + \text{engaged} + \text{cold\_drop} + 2\cdot\text{rejected})\)，写入 `bandit_posterior` 并替代硬编码固定阈值比对。
- **离线对话质量评测与回放数据集 (`eval_service.py`, `tests/eval_dataset_v1.json`)**：提供 `DialogueEvalService`（违禁词/Markdown 噪点/口语长度/人称漂移/感叹号刷屏规则评分、门卫精确率/召回率/F1 回放统计及 LLM 成对盲测裁判）与 15 条标准中文 QQ 群/私聊回放用例。
- **群聊名场面阶段月报 (`report_service.py`, `api/memory.py`)**：新增 `GroupReportService` 与只读管理接口 `GET /api/memory/groups/{group_id}/report`，严格隔离 `private_dm` 与 `private_profile`，安全汇总活跃群友、带出处的群黑话、公开名场面及总结文案。

## v2.5.0 (2026-12-08)

### 新增
- **前瞻记忆回访 v2（`proactive_service.py`, `memory_service.py`, `prompt_builder.py`, `brain_delivery.py`）**：接入轻量级事件时间抽取（`FUTURE_CUE_RE` 门控 + `reflection` 模型解析 `event_at` 与 `sensitivity`，异常时平滑回退正则），支持在日常对话中先经 `[可以顺口关心的事]` 自然关心结果，并在主动外发前过滤已汇报结果、长期不活跃用户与非私聊熟人敏感事项；支持主流程异步后台抽取防阻塞。
- **自我记忆一致性（`reflection_service.py`, `memory_service.py`, `prompt_builder.py`）**：夜间反思从群聊自身发言中提炼带有 `[M:id]` 溯源的稳定偏好、经历、观点与承诺写入 `scope="self"` 记忆，并在后续相关话题时召回注入，避免前后自相矛盾。
- **群梗来历与相关性优先排序（`db/migrations_v2_5.sql`, `reflection_service.py`, `memory_service.py`, `backup_service.py`）**：为 `group_expressions` 新增 `origin` 字段记录热梗出处，上下文注入改为优先匹配近期对话出现的词条并附带来历提示。

### 修复
- **前瞻回访覆盖死角与防尴尬边界**：修复旧版仅依赖窄正则 `PROMISE_EVENT_RE` 导致生产库长期零触发的问题；放宽 `due_at` 过期窗口至 36 小时并增加同主题 3 天去重与单人待回访上限。
- **数据迁移同步**：新增 `db/migrations_v2_5.sql` 并在 `main.py` 注册，为 `scheduled_followups` 补充 `event_at`、`sensitivity`、`source`、`evidence_msg_id`、`surfaced_at` 字段。

### 数据修复
- **生产库机器人历史发言恢复**：此前 v2.4.1 清库操作删除了 `qq_identities` 中机器人自身记录（`qq_id=2164459727`），触发外键 `ON DELETE CASCADE` 导致 `chat_messages` 中机器人历史发言丢失；本次已先完成全量 `pg_dump` 备份，随后从 `outbox_deliveries`（`status='sent'`）无损恢复 491 条历史机器人消息，并在 `AGENTS.md` 新增严禁对 `qq_identities` 执行 `DELETE` 的运维护栏。

## v2.4.1 (2026-12-08)

- **表达库防污染与检索排序修复 (`expression_service.py`, `reflection_service.py`)**: 修复 `expression_bank` 在零向量/零词法命中时因按 `id` 降序兜底而锁定最新 `group_learned` 强语境原话的问题，改按相关性优先、低 `usage_count` 轮换排序且仅在真实命中时计入使用次数；收紧夜间自动学习过滤规则，拦截分享卡片、媒体占位符、纯叠字刷屏及绑定特定卡牌/金额的原话。
- **记忆主语清晰化与画像规范 (`reflection_service.py`, `prompt_builder.py`)**: 群聊夜间反思强制写入具体群友称呼（禁止泛称「群友」导致记忆串台）并要求 `interaction_style` 保持客观中性；补充机器人自身 `bot_qq` 隔离避免自画像污染 `qq_identities`；在回复提示词中强化优先使用群友常用称呼（`preferred_address`）及自然句式节奏多样性。
- **L2 群氛围摘要大模型总结与中文分词 (`brain_service.py`, `memory_service.py`)**: 为 `build_ambient_summary` 接入 `reflection` 槽位异步摘要回调，产出 1–2 句凝练群聊氛围总结（异常时平滑回落模板）；改进中文热点词提取以支持连续汉字切词并过滤长篇 AI 绘画提示词噪音。
- **门卫软介入阈值微调与文档中文化 (`config.py`, `gatekeeper.py`, `.env.example`, `README.md`, `CHANGELOG.md`)**: 将默认 `soft_entry_threshold` 微调至 `0.70`、`group_topic_warmth_floor` 调至 `0.60`，同步更新文档与全中文更新日志，并新增 `tests/test_v2_4_1_dialogue_memory_polish.py` 回归测试。

## v2.4.0 (2026-12-07)

- **记忆相关性门控与实体隔离 RRF + 暴露衰减 (`memory_service.py`)**: 新增严格相关性门槛（向量相似度 `>= 0.56` 或词法命中）并移除无条件高重要度兜底，彻底杜绝无关旧记忆劫持当前话题；引入群聊实体亲和权重、召回次数饱和惩罚与 1-hop 联想跨用户隔离。
- **多当事人情景记忆与级联忘却 (`db/migrations_v2_4.sql`, `models/db.py`, `memory_service.py`, `api/memory.py`)**: 为 `memory_episodes` 新增 `subject_qq`、`participant_qqs` 与 `evidence_msg_ids` 字段；升级 `forget_user_data` 以级联清理关联的 `bot_reply` 回复、跨用户引用记忆、历史曾用名（`known_names`）及 Redis 情绪漂移缓存。
- **溯源校验驱动的夜间反思 (`reflection_service.py`)**: 为反思上下文打上 `[M:id]` 消息锚点，增加确定性 Python 溯源校验，拦截引用 `bot_reply` 或他人发言生成的错误 `profile_clues` 与 `episodes`。
- **结构化意图路由与动态画像隔离 (`model_hub.py`, `gatekeeper.py`, `prompt_builder.py`)**: 扩展门卫 `intent_mode`（`casual_chat` / `comment_content` / `roast_person` / `serious_advice`），在点评截图/引用/链接内容时物理隔离发言人画像特征，并为召回记忆显式标注 `[当事人]` / `[其他群友旧事]` 归属标签。

## v2.3.14 (2026-12-07)

- **审计 API 时间线精度修复与版本同步 (`audit.py`, `config.py`)**: 同步版本号；移除 `bot_replies` 对 `expanded_reply_text` 的错误兜底（改为独立的 `quoted_text` 字段），避免被引用原话污染机器人回复记录；为 `bot_reply` 标注 `role="assistant"`，防止多气泡同轮重复计数并合并 ±10 秒内的镜像主动消息记录。
- **语音指令穿透与多轮语音延续 (`gatekeeper.py`, `prompt_builder.py`, `brain_service.py`)**: 防止明确的语音要求（如「用语音/发语音/念一下」）在群活跃期被引用带的 `@他人` 或同侪让步规则误拦截；在面向机器人的 `soft_entry` 追问（如语音互动后紧接「轮到你了」）中解锁语义 `<tts>` 触发。
- **多气泡第一人称视角一致与防起哄边界 (`prompt_builder.py`)**: 强化拆句多气泡时的统一第一人称「我」视角（防止后半句抽离成「她/人家」旁观者口吻），并新增拒绝按群友起哄复读专属表白台词的护栏。
- **回归测试**: 新增 `tests/test_v2_3_14_audit_voice_and_perspective.py`。

## v2.3.13 (2026-12-07)

- **动态回复后指代锚点 (`prompt_builder.py`)**: 识别紧接机器人发言后的无图短句调侃（如「这是谁女朋友」「这谁家小孩」「没力气」），注入 `[紧接回应指代提示]` 引导将「这/她/它」指向自身前文或人设，避免误以为缺图而反问。
- **跨天每日热点简报去重 (`proactive_service.py`)**: 将候选热榜条目与过去 48 小时已发送的简报做字符 3-gram 重叠度比对并注入避重提示，防止过期 RSS 标题跨天重复推送。
- **纯 QQ 内置表情静默与热区对齐 (`gatekeeper.py`, `brain_service.py`)**: 将不带文字、图片或 `@bot` 的独立 QQ 内置 `face` 表情视为低信息反应保持静默（不触发生硬文本回复）；对齐开放群聊 `is_short_filler` 阈值与视觉媒体节奏判断。
- **回归测试**: 新增 `tests/test_v2_3_13_deixis_face_and_digest_dedup.py`。

## v2.3.12 (2026-12-07)

- **门卫倾听保持窗口与未完残句降权 (`redis_store.py`, `gatekeeper.py`)**: 当群友要求让其说完（如「听我说完/别插嘴」）时开启 35 秒倾听保持窗口，暂停打断其后续分句直至收尾或提问；对未完接续片段（「但是…」「然后…」「也就是说…」）自动将 `soft_entry` 门槛提高 `+0.14`。
- **防复读提示与作息人设保护 (`prompt_builder.py`)**: 检测同一发言人短时间重复发送相似内容，引导换用更温暖鲜活的角度回应而非复读上一句；明确禁止「反正我不用睡」类破坏拟人作息的发言，也不死抱他人旧话题不放。
- **纪念日广告误报与 Few-Shot 质量过滤 (`reflection_service.py`)**: 收窄纪念日触发词（`认识一` → `认识一年`/`认识一周年`/`认识一百天`/`认识一个月`）并拦截含链接、邀请码或推广文案的消息进入闪光灯记忆；过滤 `few_shot` 自动收录中的高频套话。
- **回归测试**: 新增 `tests/test_v2_3_12_listening_and_memory_guards.py`。

## v2.3.10 (2026-12-05)

- **拟人化记忆体系（模糊痕迹理论 + A-MEM 1-Hop 联想召回）**: 新增三级记忆清晰度（`vivid` / `impression` / `fuzzy_gist`）与高显著度/纪念日闪光灯保护，并在零额外数据库查询下对召回候选做 1-hop 联想扩散（`[顺带联想]` / `[模糊印象]`）。
- **拟人化情绪耦合 (`MoodDriftService`)**: 新增非对称情绪惯性（负向情绪以 1.25 倍半衰期缓慢回落）、跨用户敌意隔离盾（负向情绪仅向全局心境溢出 8%，正向溢出 25%）、信任调制的共情/哄人敏感度，以及由记忆唤起的情绪共振（`apply_memory_resonance()`）。
- **短输出思考防截断与主动外发打磨 (`model_hub.py`, `proactive_service.py`, `memory_service.py`)**: 在非反思短输出调用（`max_tokens <= 200`）自动关闭深度思考并在推理耗尽 Token 时自动无思考重试 1 次；清理 RSS 标题前缀、智能按标点断句、从 `AmbientSummary.topics` 排除机器人发言，并在模型返回空内容时宁可静默也不用机械兜底话术。
- **语音一致性与记忆防过拟合 (`brain_delivery.py`, `brain_service.py`, `prompt_builder.py`)**: 剥离多余 `[emotion]` 标签并将多段语音合并为单条纯净记录；情景记忆时效衰减改为真实 `created_at` 间隔并加入 18h/6h 召回冷却，强化多人归属与防中英夹杂规则。
- **回归测试**: 新增 `tests/test_v2_3_10_ops_polish.py`。

## v2.3.9 (2026-12-03)

- **三速异步状态模拟引擎 (`mood_service.py`)**: 在原有双速 PAD 情绪状态机基础上扩展慢速关系层与生活节律模拟——新增 `simulate_tick()` 纯数学后台节律推进（0 token、毫秒级同步作息情绪底色与 `social_battery` 社交电量自然回充），以及 14 天半衰期有界 EMA 关系信任（`trust` / `trust_tier`）与 48 小时自动过期的小约定提醒（`pending_expectation`）；所有状态统一翻译为自然中文心境提示注入 Prompt，杜绝原始浮点数污染。
- **后台调度器连续模拟接入 (`scheduler.py`, `main.py`)**: 将 `mood_service` 接入 `CoreScheduler.run_tick()`，每 15 分钟随 `life_schedule` 同步自动推进一次全局氛围与社交电量模拟，保证热路径随时抽取最新预模拟状态。
- **主链路低延迟快照与真实作息对齐 (`brain_service.py`, `prompt_builder.py`)**: 主回复热路径先以零写入 `get_snapshot()` 读取预模拟情绪效价驱动情景记忆召回，再结合真实 `l5_self_state`（作息情绪与精力）刷新即时交互状态；`<appraisal>` 评估块向后兼容可选 `dt`/`trust` 与 `expect` 字段解析。
- **回归测试与文档同步 (`tests/test_v2_3_9_async_state_sim.py`, `README.md`)**: 新增后台节律模拟、社交电量耗尽/回充、慢层信任 EMA 防抖与有界衰减、`<appraisal>` 扩展字段及调度器联动测试，并同步 `README.md` 版本徽标至 `v2.3.9`。

## v2.3.8 (2026-12-03)

- **启动入口门卫默认阈值对齐 (`config.py`, `.env.example`)**: 同步 `Settings` 中的 `soft_entry_threshold`（`0.66`）、`group_topic_warmth_seconds`（`300.0`）与 `group_topic_warmth_floor`（`0.55`），修复 `main.py` 透传旧配置默认值导致新校准在重启后被覆盖的问题。
- **TTS 纯标点过滤兼容日语假名 (`tts_service.py`)**: 将 `clean_text_for_tts` 的可朗读字符判定改为 Unicode `isalnum()`，修复「ありがとう」「おはよう」等纯平/片假名日语被误判为空内容的问题，同时继续拦截纯标点、省略号与纯表情。
- **回归测试与文档同步 (`tests/test_v2_3_8_fixes.py`, `README.md`)**: 新增启动装配门卫阈值一致性与多语种 TTS 过滤回归测试，并同步 `README.md` 版本徽标至 `v2.3.8`。

## v2.3.7 (2026-12-03)

- **表达库清洗与抓取防脏过滤 (`expression_service.py`, `reflection_service.py`)**: 重写旧版 `expression_bank` 种子语料去除「呀/嘛/咯/好家伙/笑死」等 AI 套话回灌；给 `_harvest_real_group_expressions` 增加短水词、重复叠字及测试问句过滤。
- **多人热聊防断联 (`brain_service.py`)**: 将 60 秒全群 `soft_entry` 突发节流上限从 2 次放宽至 4 次，避免 2–3 位群友连续起哄接茬时突然静音。
- **进化队列与长周期表维护 (`reflection_service.py`, `scheduler.py`)**: 降低 `group_expressions` 自动晋升门槛至 `usage_count >= 2`，自动过期 14 天以上积压的 `pending` 进化建议；为 `usage_metrics` 与 `outbox_deliveries` 增加 90 天保留期清理。
- **TTS 音频模块解耦 (`tts_audio.py`, `tts_service.py`)**: 将纯 Python MP3 帧解析与静音点无损切分拆出至独立模块 `tts_audio.py`，保持 `tts_service.py` 完全向后兼容。

## v2.3.6 (2026-12-03)

- **人设回血与去 AI 腔 (`persona.json`, `prompt_builder.py`)**: 恢复小呆呆标志性的微茶示弱、轻撩拉扯与偏心护短设定（群聊推拉点到即止、私聊/高熟度更黏人直球）；开放恋爱/人机恋与情感观点话题，禁止以「没谈过/超纲了」敷衍拒答，支持纸上谈兵拆 2–3 条自然气泡回复；解锁 `profile_schema.py` 群聊熟度指引中的微茶反撩权限，修复 `split_natural_bubbles` 中文句号后无空格不拆气泡的 Bug，禁用「硬撑」「嗓子要留着」「对待服务员」「吵架别翻旧账」等 AI 科普/拟人套话，并鼓励锐评模式在真实画像基础上增加幽默脑补。
- **画像锐评真正落地 (`prompt_builder.py`, `brain_service.py`)**: 新增锐评/点评模式，要求结合目标群友画像（兴趣、互动风格、近期动态与好感/熟度等级）进行偏心美化或熟稔调侃，豁免极短句限制；支持「锐评一下他/楼上」自动解析最近发言人并透传好感等级。
- **TTS 长语音防截断与意图覆盖 (`tts_service.py`)**: 300 字内整段一次提交豆包 V3 合成以保证最佳语流与情绪连贯性，实测超限时直接对成品 MP3 按句间静音点无损切分为多段均衡音频发送（零额外字符消耗、无重新起调接缝）；超过 300 字再按文本分段；补齐「用英语/日语背诵」「用语言自我介绍」等口语语音意图识别。
- **主动性解锁 (`reflection_service.py`, `proactive_service.py`)**: 对齐门卫打分刻度：群热区底线 `group_topic_warmth_floor` 降至 `0.55`、窗口拓宽至 `300s`，常规 `soft_entry_threshold` 降至 `0.66`（夜间自适应封顶 `0.70`）、连续回合加罚减半至 `+0.04/轮`（防群友热聊接茬被误拦）；同时拦截纯标点 TTS 正文避免豆包 `45002001` 报错（防 120s 无人接茬导致阈值飙升锁死发言），调整收紧/放宽阈值至 `<0.30` / `>=0.55`；放宽承诺回访正则与冷群冒泡条件（沉默 4h 起触发，无精确新闻命中时回落近期群聊话题或热榜）。

## v2.3.5 (2026-12-02)
- **群友画像软预算智能取舍与防认错人修复（`profile_schema.py`、`brain_service.py`、`prompt_builder.py`）**：
  - 重构 `format_acquaintance_brief` 为分级软预算拼接（默认软上限 220 字、按标点自然收口而非硬截断）：优先保留称呼/别名、互动风格、特点与近期状态，雷区文案过长时自动压缩核心短语，避免长雷区把整个画像截空。
  - 修复群聊别名反查跳过当前发言人本人导致“本人问自己外号反而认错成别人”的问题，命中本人时显式标注「即当前发言人本人」并在发言人锚点中带出常用称呼；补充“未知外号直接反问、绝不瞎猜认人”护栏。
- **WebUI 外观设置抽屉关闭体验修复（`Overlays.tsx`、`AppearanceDrawer.tsx`）**：分离遮罩与抽屉层级（`z-[60]`/`z-[70]`），给右上角关闭按钮补齐显式 `onClick` 兜底与 `shrink-0`，并在抽屉底部新增「完成」退出按钮，避免被右上角 Toast 提示遮挡导致难以退出。

## v2.3.4 (2026-12-02)
- **WebUI Token 消耗趋势图自适应排版修复（`web/src/pages/monitor/OverviewPage.tsx`）**：移除柱条硬编码 `min-w-[36px]` 与横向滚动条，按数据点数量动态调整间距与柱宽上限（少量数据时自动加宽加间距，24 小时 / 30 天 / 90 天视图在常规浏览器宽度下均可一次性完整展示，无需左右拖动），同步优化紧凑数据下的横轴与顶部数值防重叠显示。
- **GitHub 仓库文档与实机展示优化**：新增 `docs/screenshots/` 脱敏控制台实机截图（运行观测概览、模型总控中心、意识海记忆管理），完善 `README.md` 顶部状态徽章与功能预览区块。

## v2.3.3 (2026-12-02)
- **真实群聊表达闭环（`expression_service.py`、`reflection_service.py`）**：
  - 夜间反思新增 `_harvest_real_group_expressions`，严格排除机器人自身发言防自我污染，自动从本群 90 秒内的高互动真人短回复中抽取自然接话存入 `expression_bank`（`source="group_learned"`，每次最多 3 条、总量封顶 60 条）；检索时优先加权真实学习样本并记录 `usage_count`。
  - 群黑话 `GroupExpression` 累计出现 ≥ 3 次且已有模型释义时自动从 `pending` 晋升为 `approved`，打通离线反思到线上生效的闭环。
- **上下文硬预算瘦身（`prompt_builder.py`）**：收紧 `briefing_text`（1600→800）、`l2_ambient_summaries`（1000→500）、`l1_working`（近 12→10 条，单条 280→180 字）和 `fast_search_text`（2400→1600）字符上限，降低单轮输入 Token 膨胀并提升 Prompt Cache 命中率。

## v2.3.2 (2026-12-02)
- **去 AI 味与去口癖重构（Prompt 与生成顺序）**：
  - **后置 `<appraisal>` 与末尾风格锚点（`prompt_builder.py`）**：将 `<appraisal>` 隐式认知评估移至聊天正文最末尾，切断结构化剖析对第一口语气的旁白腔污染；在动态系统提示最末尾增加“真人群聊底线”约束，允许 2–10 字直给与极短词回复。
  - **清理语音示范口癖与多段戏精标签**：移除语音提示词中写死的 `诶不是`、`行吧行吧`、`憋着笑打趣` 示范句，限制 TTS 情绪标签为单个 2–6 字稳定情绪词，禁止多段转折脚本与滥用 `……`/`——`。
  - **策略轮转与口癖冷却（`detect_recent_bot_cliche_streak`）**：扩展检测近 4 轮高频口癖起手（`行吧/行行行/诶不是/你这`）、反问句尾（含 `？`/`是吧`/`吧`/`满意没`）及连续二段式逗号点评，命中时强制下一轮切换单句直给。
- **采样参数与群聊连发节奏优化**：
  - `config.py` / `model_hub.py` / `brain_service.py` / `main.py` 调优默认采样参数（`main_brain_temperature=0.82`、`main_brain_frequency_penalty=0.35`），新增并透传 `main_brain_presence_penalty=0.20`；群聊防抖窗口 `debounce_window_seconds` 调整至 `3.5s`。
  - 为群聊 `soft_entry` 增加 60 秒短窗疲劳节流（单群 60 秒内最多触发 2 次，超过自动静默跳过，`direct_pass` 不受影响），消除连发表情包时的机械秒回连击。
- **默认人设与表达库清理**：更新 `persona.json`（`echosea_v2_3_2`）与 `expression_service.py` 默认种子，精简表演腔形容词，重写为长短错落的真实群聊 Few-shot 并扩充高频口癖禁用词。

## v2.3.1 (2026-12-02)
- **豆包语音合成 3.0 适配与测活**：`tts_service.py` 默认 V3 `X-Api-Resource-Id: seed-tts-3.0`（保留 `S_` 复刻音色自动回退 `seed-icl-2.0` 及 `model_type: 4` 作用域隔离），支持 `pitch_rate` 与 V3 单/双 Key 鉴权；`model_hub.py` 补齐 TTS 槽位真实测活。
- **TTS 全局串行默认化与 WebUI 热生效并发配置**：新增 `TTS_MAX_CONCURRENCY`（默认 `1`），改用实例级全局信号量同时约束多段与跨会话合成；模型控制中心 TTS 槽位开放「最大并发数」与「模型版本 (`X-Api-Resource-Id`)」配置并支持热生效。
- **WebUI 模型拉取与选择**：新增 `POST /api/providers/discover-models` 与前端搜索式模型选择器，支持按 URL + Key 拉取 OpenAI 兼容 `/models` 列表（编辑留空 Key 自动复用数据库已加密密钥），火山引擎 TTS 自动提供 3.0 推荐音色列表。
- **在线更新器修复**：`ops/updater/host_updater.py` 修复容器短 Commit SHA 导致健康预检失败的问题，并将 `/inspect` 锁获取改为短超时等待，消除与 `/check` 连续调用时的瞬时 `409` 报错。

## v2.3.0 (2026-12-01)
- **情感核心架构升级（Affective Core）**：
  - **双层 PAD 连续情感状态机（`mood_service.py`）**：将全局单桶情绪拆分为全局慢变心境（`mood:drift:global`，半衰期 6 小时）与分人快变情绪（`mood:user:{qq_id}`，半衰期 1.5 小时，65%/35% 融合并向全局温和溢出 25%），持久留存每人的 `last_cause` 因果与 `last_thought` 内心余温；新增低落倾诉感知（`warm_concern`）与连续恶意挤兑边界保护（`negative_streak >= 3` 切入 `cool_boundary`，防止情绪过载麻木或无底线讨好）。
  - **单次输出 `<appraisal>` 隐式认知评估链 + 有边界的温暖（`prompt_builder.py`、`brain_service.py`）**：在私聊与 `direct_pass` 轮次引导主脑在正文前输出极简隐藏 `<appraisal>` 标签（零额外 RTT、不破坏 Prompt Cache），后端在贴表情/TTS/防 AI 味清洗前彻底剥离并回写 PAD 状态；静态系统前缀固化“有边界的温暖”准则，拒绝客服式安慰套话。
  - **情感注意力有状态记忆 EASM（`models/db.py`、`memory_service.py`、`reflection_service.py`、`db/migrations_v2_2.sql`）**：为 `memory_episodes` 新增 `emotion_valence`（-1~1）与 `emotional_salience`（0~1）字段并注册启动期幂等迁移；L3 混合 RRF 检索叠加情绪显著度与同频共鸣加权，30 天记忆代谢对高情绪记忆放缓衰减（`0.88x` vs `0.75x`），夜间反思同步标注情感效价与显著度。
- **TTS 语音管线与群聊自然度增强**：
  - 实现双层语音意图检测（正则护栏 + 主脑语义 `<tts>` opt-in）、整段优先合成与 `Semaphore(3)` 并发多段合成、句内括号语音情绪 cue 提取、呼吸停顿标点归一化、场景感知 V3 `context_texts` 基线与 `httpx.AsyncClient` 长连接复用。
  - 增强语音触发容错（`用语言说`/`念这个`/`读这首`）与 `read_quote` 情绪 cue 透传；纯 `?` 跳过误触点赞，静默贴表情回应同步回写 L1 `chat_messages` 防止角色失忆。
- **核心模块拆分与运维治理**：
  - 将 `brain_service.py` 拆分为 `brain_delivery.py`、`brain_media.py`、`brain_feedback.py` 三个 Mixin 模块；`CoreScheduler` 新增 `pipeline_traces`/`self_life_states` 30 天保留期清理；`host_updater.py` 支持自动清理旧回滚镜像；新增 `db/migrations_v2_2.sql`（含清理重复索引 `ix_pipeline_traces_req`）与 `.github/workflows/docker-publish.yml`。

## v2.2.1 (2026-12-01)
- **豆包 TTS V3 情感与语气标签全链路透传（基于最新 `0e0693a` 多段语音管线）**：
  - **主脑语音协议升级（`prompt_builder.py`）**：语音回答时允许主脑在 `<tts>...</tts>` 内句首或情绪转折处附轻量中文语气标签（如 `[轻快偷笑]`、`[装委屈]`），最多 2–3 段自然变调。
  - **先解析再清洗 + 逐段情感演绎（`tts_service.py`）**：新增 `parse_tts_emotion_segments`、`strip_tts_emotion_tags`、`resolve_v3_context_text` 与 `resolve_v1_emotion`；在清洗剥离方括号之前先提取每段语气标签，并与现有 `synthesize_segments_and_record` 多段合成无缝衔接，保证标签**绝不被念出来**、降级发文字时也不会泄露原始标签。
  - **火山引擎 V3 `additions` 原生适配**：`/api/v3/tts/` 请求体新增 JSON 序列化 `req_params.additions`，自动透传自然语言情感指令 `context_texts`（不额外计入 TTS 字符费用），对 `seed-icl-2.0` / `S_` 复刻 2.0 音色自动附加 `model_type: 4`，并同步把中文标签映射至 V1 `audio.emotion` 与 `TTSDelivery.emotion` / 链路追踪 `style_tags`。

## v2.2.0 (2026-11-30)
- **真人群友化表达重构（去 AI 表演腔）**：
  - 调整主脑默认采样参数（`main_brain_temperature` `0.98 → 0.78`，`main_brain_frequency_penalty` `0.3 → 0.05`），消除高惩罚下的中文语序拼接与抽风。
  - 精简 `persona.json`（`echosea_v2_2`）与 `expression_service.py` 默认表达种子，去除 `40%/30%/20%/10%` 百分比混腔与高密度“呀/嘛/咯”发嗲三段式，改为 3–15 字自然群友口语；明确禁止大群排他恋爱台词、禁止假装上线打游戏/下线睡觉、禁止硬缝旧记忆。
  - 将 `LifeScheduleService` 昼夜作息从“每轮强塞 Prompt 演困倦”改为**静默调节行为阈值**（深夜低精力自动抬高门卫沉默门槛），并将 `l2_ambient_summaries` 移出半静态前缀以提升 Prompt Cache 命中率；增强 `detect_recent_bot_cliche_streak` 的相邻复读检测。
- **外围情境感知与自然互动节奏**：
  - 新增 Redis 滑窗**群聊空气/节奏感知**（`record_group_rhythm` / `get_group_rhythm`），自动识别短水词刷屏、认真问事与多人热聊；热窗口内对「我了/666/哈哈」类低信息短水词取消 `0.35` 折扣，优先沉默或以低打扰 `set_msg_emoji_like` 贴表情回应（90 秒冷却），并提前启动连续轮次收紧。
  - 新增 **链接与 QQ 分享卡片轻解析**（`WebPerceptionService.preview_links`，SSRF 防护 + 10 分钟缓存），自动把群友转发的卡片/链接标题摘要注入上下文；新增群聊首句自然输入停顿（`natural_first_bubble_delay_max_seconds`）。
- **私聊跨群别称反查与 P1 可观测性清噪**：
  - 新增只读社交工具 `lookup_group_member`（支持按外号/昵称/群名片反查 QQ 号与活跃群号）并允许与 `ping_group_member` 在单轮内两步链式调用；私聊启用社交工具时自动注入活跃群摘要，单活跃群下 `ping_group_member` 自动缺省 `group_id`。
  - 修复 `model_hub.py` 推理模型正常发起 `tool_calls` 时误报 `returned empty content with reasoning_content` 告警；补齐 `tts_service.py` 合成后回写 `last_health_status` / `last_health_ms`；拓宽 `mood_service.py` 日常群聊互动词表；清理 `ops/searxng/settings.yml` 中失效/缺配置的引擎。

## v2.1.1 (2026-11-29)
- **群聊与私聊黑白名单（完全拦截）**：
  - 新增全局入站访问控制（`global:access_control`），群聊与私聊均支持 **黑名单模式 / 白名单模式 / 全面停用**，并保留 `ADMIN_QQ` 私聊免拦截开关。
  - 被拦截消息在入站首层（`handle_raw_onebot_event` 与 `enqueue_or_handle_raw_event`）彻底丢弃，**不写入 `ChatMessage`、不更新熟人画像、不触发图片视觉/语音识别，也不消耗任何大模型 Token**。
- **QQ 自主社交动作与行动真实性闭环**：
  - 新增 `SnowLumaAdapter.CapabilityProbe`：连接协议端时自动探测支持的扩展能力，不支持的动作不注入主脑 `tools` 清单；运行期遇 unsupported 自动熔断关闭。
  - 实名动作回执闭环：支持 `ping_group_member`（跨群 `@` 喊人）、`send_poke`（双向戳一戳）、`peek_group_recent`（只读查看同群近期公开消息）、`set_msg_emoji_like`（贴表情回应）；写入 `ChatMessage`、`OutboxDelivery` 与 `action_audit_logs` 账本。
  - 新增零成本后置“假执行”防幻觉拦截：未真实调用写操作工具却口嗨声称“已去群里喊人/戳人”时，自动触发轻量重写纠偏或诚实兜底。
  - 双向戳一戳合批防抖（`PokeDebouncer`，8–10 秒连戳只回 1 次并回传连戳次数）与 30 秒内熟人秒撤回低概率调侃（每日上限保护，绝不复述原文）。
- **弹性防骚扰引擎与 4 级情境隐私**：
  - Redis 状态机 `social_budget:{scope}:{target_qq}`：积极反馈使冷却指数缩短至最低 2 分钟，冷场按 ×2.2 指数拉长至数小时，显式消极触发 24h 熔断；叠加单群每小时上限与夜间 `00:00–07:30` 保护。
  - 将原先二刀切私聊记忆升级为 **4 级情境隐私（`L0` 公开日常 / `L1` 轻私密卖关子，只注摘要 `[可卖关子、禁泄底]` / `L2` 高度隐私 SQL 物理封口 / `L3` 授权转述）**；支持私聊“刚才那个别往群里说”一键升级 `L2` 及 WebUI `L0 / L1 / L2` 徽章切换。
- **QQ 账号权限自治与管理员 HITL 审批流**：
  - 支持 `request.friend` 与 `request.group`（以及临界跨群动作）三档路由；待办持久化至 PostgreSQL `pending_admin_approvals`（24h 过期兜底、重启不丢）；支持 `ADMIN_QQ` 私聊自然语言（`同意/加吧/进吧/拒了`）或 WebUI 审批；非管理员拉进的新群默认开启仅观察静默模式。
  - 新增 `action_audit_logs` 审计账本与一键“动作黑名单”（禁跑腿但保留普通聊天）。

## v2.1.0 (2026-11-29)
- **WebUI 彻底重构（四域运维控制台）**：
  - 将原有 9 个平级散页收拢为 **「运行观测 / 记忆与表达 / 能力配置 / 系统运维」** 四大一级域与 15 个二级路由，桌面端支持 `Cmd/Ctrl+K` 全局命令跳转与 480px 详情滑出抽屉，平板自动收敛 64px 图标栏，移动端重排底部高频 5 格导航与底部上滑 Sheet。
  - 落地 **浅色 / 深色 / 跟随系统** 三态外观（首帧同步防闪白）、**5 套主题配色 × 5 套二次元预设 WebP 壁纸库**（按需加载）与 **自定义壁纸（前端 Canvas 压缩至 WebP 存 IndexedDB，零服务器开销）**，配合四层合成管线（9 宫格焦点、氛围染色、毛玻璃透明度/模糊度滑块、高密度排障区 ≥ 92% 不透明护栏）。
  - 全站切换至 **React 19 + TypeScript + Vite + Tailwind CSS v4 + Radix Primitives + TanStack Query + Zod + Sonner** 纯静态编译直出至 FastAPI（香港 2 GB 宿主机零额外常驻内存），实现局部独立加载/重试、消灭原生 `confirm()`、所有写操作绑定 `isPending` 防连点、表单内联纠错与线上人设/沙盒实验室彻底隔离。
- **6 项向后兼容后端接口增强与 SPA 路由回退**：
  - `GET /api/dashboard/traces` 支持 `group_id`、`stage`、`status`、`since`、`offset`、`limit` 过滤分页与 `X-Total-Count` 响应头。
  - `GET /api/memory/identities` 与 `GET /api/memory/episodes` 支持 `q` 关键字检索、`group_id`、`include_archived` 与分页；`GET /api/stickers` 支持 `q`、`status` 与分页，并在 `PATCH` 返回完整标签/语境字段。
  - 新增 `DELETE /api/persona/configs/{id}` 恢复继承全局默认，新增 `PATCH /api/persona/versions/{id}` 编辑未激活人设草稿（拒绝直接改动生效中版本）。
  - 新增 `POST /api/alerts/channels/{id}/test` 单通道连通性测试（返回耗时与错误明细），通道列表返回脱敏 `config_summary`。
  - FastAPI 为 `/monitor/*`、`/memory/*`、`/config/*`、`/system/*` 与 `/login` 提供 SPA History 回退及静态资源长效缓存头。

## v2.0.0 (2026-11-28)
- **线上止血与基建对齐（原 v1.9.8 规划全量合并）**：
  - **每日简报 Round-Robin 交错抽样**：`WebPerceptionService.refresh_daily_briefing()` 由逐源截断改为按启用源轮询交错抽样（上限 15 条），保证 IT之家、Solidot、少数派、V2EX、机核网均衡入榜。
  - **视觉缓存原子 Upsert**：`ImageVisionCache` 并发写入改用 PostgreSQL 原生 `INSERT ... ON CONFLICT (phash) DO UPDATE` 与 SQLite `begin_nested()` 异常回查，根除 `image_vision_cache_phash_key` 唯一键冲突。
  - **自发表情包写回 L1**：发图成功后同步记录带视觉标签与 `request_id` 的轻量 `ChatMessage`，消除“偷完图转身忘”的失忆问题。
  - **身份过滤与重名别名保护**：`BOT_QQ` 仅保留静态外键存根，不刷新群名片与成员列表；门卫在显式 `@` 或引用回复他人时禁止同名词别名（如“呆呆”）误抢话头；SearXNG 禁用持续报错的 `baidu` / `sogou`；`pgvector` 向量列迁移至 1024 维并全量回填。
- **去段子味与「微茶撩拨」表达重构**：
  - 消除人设中的负向词债（粉象效应），改为“40% 自然接话 / 30% 微茶示弱轻撩 / 20% 轻俏皮吐槽 / 10% 正经解答”正向锚点与 8 组多轮示范；主脑开启云端 `temperature=0.98` + `frequency_penalty=0.3`（不兼容接口自动降级重试）。
  - `prompt_builder.py` 新增应用层“伪 DRY”连续句式防复读检测：若最近 2 条回复连续出现“你这/咋”或反问句尾，当轮注入一次性换腔提醒。
  - 新增 `ExpressionBankService` 动态 `Situation → Style` 表达池（支持 `bge-m3` 向量与二元组混合检索）。
- **全感官陪伴与活关系（v2.0 核心能力）**：
  - **QQ 富媒体入站解码与云端 ASR**：`SnowLumaAdapter` 支持解码 `[CQ:json]` 小程序/链接卡与 `[CQ:forward]` 合并转发展开（限深展开），新增零本地内存占用的云端 `asr` 槽位（`CloudASRService`）解码群友 `record` 语音条。
  - **4D 画像语义晋升与熟度分层**：夜间反思支持 LLM 语义合并 `candidate_clues` 晋升至 `stable_traits` 与互动频次驱动的熟度成长（`stranger → acquaintance → close_pal`），并按熟度与私/群聊切换陪伴分寸提示。
  - **极克制主动触达与表情包 120s 闭环**：新增 `ProactiveOutreachService`（随口约定事件回访 + 冷群 >6h 且简报命中群兴趣时每日最多 1 次冒泡）；发图后 120 秒内根据笑声/跟图或冷场自动调整 `selection_weight`。
- **长期记忆矛盾消解、多方话轮与安全护栏（原 v2.1 加固全量合并）**：
  - **记忆矛盾消解（`ADD / UPDATE / INVALIDATE`）**：写入 `memory_episodes` 前识别状态反转/冲突旧事实并标记 `invalidated_at` / `superseded_by_id`，召回层严格过滤已失效记忆。
  - **多方“相邻对”避让 & 双维情绪微漂移**：门卫增加 `pending_pair(A→B)` 90s 话轮避让；新增 Redis 双维情绪状态机 `MoodDriftService`（`valence / arousal`，1.5h 半衰期回归作息基线）。
  - **防注入隔离、防封号护栏与排障工具**：不可信群聊消息与网页正文隔离在 `<untrusted_user_input>` / `<untrusted_external_data>`；`SafetyGuardService` 拦截系统提示词泄漏与诱骗复读高危词；新增 `TTS_DAILY_CHAR_LIMIT` 日语音字符熔断；WebUI 新增一键导出脱敏诊断包与真实群聊切片 A/B 回放评测。

## v1.9.7 (2026-11-28)
- **内置热点预设源替换与本地备份持久化**：
  - `HOT_SOURCE_PRESETS` 将已失效返回 HTML 的 `36氪快讯` 替换为实测可用的公开科技 RSS 源 `IT之家`（`https://www.ithome.com/rss/`）与 `Solidot 奇客`（`https://www.solidot.org/index.rss`）。
  - `BackupService` 默认本地备份目录从 `./backups` 迁移至持久卷目录 `data/backups`（对应容器 `/app/data/backups`），确保快照在容器重建后不丢失。

## v1.9.6 (2026-11-28)
- **群聊社交反馈闭环与门卫自调参修正**：
  - 修复 `CompanionPipeline._evaluate_inbound_social_feedback()` 忽略纯表情/图片引用且仅靠 19 个静态夸奖词判定 `engaged` 的问题，新增门卫后段 `_confirm_post_gatekeeper_engagement()` 闭环：当群友在 120 秒内通过关注窗口追问（`attention_passed`）、群话题余温接茬（`group_warmth_passed`）或直接跟 Bot 续聊时自动回填 `engaged` 并强化召回的 L3 记忆，消除连续对话被误记为冷场（`cold_drop`）抬高主动接话门槛的偏差。
- **L3 情景记忆相关性门槛与 L2 旁听摘要瘦身**：
  - `MemoryService._hybrid_rank_episodes()` 引入相关性门槛（词法命中、`vec >= 0.38` 或纪念日优先；纯闲聊无命中时仅保留最多 2 条高重要度记忆），并将默认召回上限收敛为群聊 `4` 条 / 私聊 `6` 条（无查询词时 `2` / `4` 条），显著降低每轮无关上下文与 Prompt Token 消耗。
  - `build_ambient_summary()` 自动解析图片缓存摘要并提炼高频 `topics` 关键词，注入检索收紧至 24 小时内最近 2 条。
- **多模态视觉压缩、GIF 识别纠偏、缓存与表情打标优化**：
  - `MultimodalService` 对大图/长截屏按比例缩放至 768px 以内（后台摘要 640px）并转码轻量化 JPEG，大幅降低视觉摘要 Token 与耗时；`ImageVisionCache` 新增 Hamming 距离 `<= 4` 近似缓存命中；`download_image_bytes()` 增加瞬断重试并将超时放宽至 4.5s（偷图插件同步放宽至 4.0s）。
  - `caption_image_items()` 为动态 GIF 3×3 抽帧图提供专属提示词，避免把动图抽帧误判为“九宫格”或“多个重复画面”；`StickerService.get_top_approved_tags()` 增加确定性排序稳定 KV Prefix Cache，`auto_tag_with_context()` 强化以图片画面为主导生成标签。
- **夜间反思身份隔离、黑话过滤、RSS 容错、作息去重与 Embedding 探活**：
  - `ReflectionService` 在群聊反思记录中显式区分 `[我/机器人]` 与 `[群友]`，严禁将人类群友行为写入人设建议或将机器人混入群友画像；过滤机器人本名、单个 Emoji 与超长句黑话，保留 LLM 释义并去重/限流人设建议。
  - `WebPerceptionService._parse_feed_titles()` 增加非法控制字符清理、裸 `&` 自动转义及正则兜底解析，修复 `36氪快讯` 等不规范 RSS 解析失败；`_fetch_feed()` 补充标准浏览器请求头。
  - `LifeScheduleService.sync_current_state()` 同日同时段状态未变化时就地刷新时间戳，避免 `self_life_states` 每日重复堆积近百条冗余记录。
  - `ModelHubService.embed_text()` 成功时同步刷新健康状态与耗时，`probe_provider()` 支持对 `embedding` 槽位直接探活 `/embeddings` 接口。

## v1.9.5 (2026-11-27)
- **群聊表情包当轮直看与多模态缓存全链路修复**：
  - **修复 `soft_entry` 群表情包失明**：`_collect_vision_context()` 在 `soft_entry` 下对纯图/纯表情消息、QQ 表情包（`mface` / 非 0 `sub_type` / 摘要含「表情」/ GIF）以及关注窗口内图片（`target="bot"`）立即同步解码或命中 `dHash` 缓存，当轮直通 `main_brain`；提高 `soft_entry` 输出上限（看图 `320` / 纯文 `220`）避免思考模型截断正文，并在 `prompt_builder.py` 的纯图/纯表情用户消息中显式标注附图或缓存画面摘要。
  - **消除重复下载、QQ 链接轮换失配与打标竞态**：`MultimodalService.lookup_or_prepare()` 命中 `dHash` 缓存时刷新最新 `source_url`，并将 `phash` 通过 `flag_modified` 回写至 `ChatMessage.media_meta`，`resolve_media_hints_map()` 支持按 `phash` 与 `source_url` 双轨命中；`soft_entry` 复用已下载字节（`_prefetched_bytes`）在回复后异步升级客观视觉摘要；`AutoStickerReactionPlugin` 放行 `sub_type=7` 等非 0 表情包并在异步打标前串行等待/补齐客观画面摘要，消除误打标竞态。

## v1.9.4 (2026-11-27)
- **表情包发图频率节流、防重复与偷图自学习修复**：
  - **发图冷却与轮次间隔**：新增 `STICKER_COOLDOWN_SECONDS=180` 与 `STICKER_MIN_REPLY_GAP=3`（经 `StateStore` 持久化记录每会话上次发图时间与无图回复计数），同时收敛 `prompt_builder.py` 斗图配图提示词为低频克制触发；`StickerService.pick_sticker_for_tag()` 规避最近已发的 12 张表情，并在审核/导入/删图后即时失效 `top_tags` 缓存。
  - **自动偷图权限容错与照片过滤**：`Dockerfile` 预创建 `/app/data/stickers` 并移交 `companion` 用户权限；`StickerService` 本地缓存落盘增加 `OSError` 安全降级与再次出现时自动回填，避免权限或磁盘异常中断偷图入库；`AutoStickerReactionPlugin` 过滤显式普通照片/截图（`sub_type=0`），专注采集 `mface`、表情包（`sub_type=1` / 摘要含「表情」/ GIF）；OneBot v11 发送正式采用标准表情段（`sub_type=1`）并支持本地 `base64://` 回退。
  - **视觉辅助增强打标与反思清理**：`auto_tag_with_context` 优先结合 `ImageVisionCache` 画面摘要与聊天上下文生成精准中文情绪标签；夜间反思 `_review_pending_stickers()` 在入审前尝试回填或淘汰已失效的 QQ 临时链接（`multimedia.nt.qq.com.cn` / `qpic.cn`）。
- **思考模型辅助调用静默失效修复与多模态格式增强**：
  - 修复 `deepseek` / `qwen` 等思考模型在 `vision_caption`（图片后台摘要）、`reflection`（夜间反思与表情自动打标）及节点探活中未关闭思考导致耗尽 `max_tokens`、正文返回为空的问题：`ModelHubService` 在 `disable_thinking=True` 时同步下发 `thinking={"type": "disabled"}` 与 `reasoning_effort="none"`，并在出现空正文配非空 `reasoning_content` 时记录告警；提高 `vision_caption`（120）、`auto_tag`（240）与反思提取（1500）输出上限。
  - `MultimodalService.lookup_or_prepare()` 改为按文件头魔数自动识别 PNG / GIF / JPEG / WebP MIME 类型及动态 GIF（不再仅依赖 `.gif` URL 后缀）。
- **人物归属认知与意识海体验优化**：
  - 修复群聊/私聊中提及、引用或直呼别名（含群名片与 `preferred_address`）关联其他群友时注入其公开 4D 画像；隔离 3D 意识海层叠上下文，确保弹窗抽屉不被星图遮挡。

## v1.9.3 (2026-11-27)
- **3D 记忆意识海重构与 WebUI 深海观测站视觉升级**：
  - **3D 发光星海与悬停名片/记忆摘要**：将 `frontend/js/sea.js` 升级为零依赖 3D 轨道相机星图，默认以发光顶点 + 精简名称呈现，中心始终锁定在 `EchoSea · 意识核心` 并自动避开右侧详情抽屉占位；鼠标悬浮光点即弹出对应人物名片卡或记忆摘要卡，支持「人物 · 记忆」精简视图与「全量五层」切换、关键词检索直达、按群域筛选与 `3D / 2D` 切换。
  - **记忆图谱增强与直接管理**：`GET /api/memory/graph` 补充 `include_archived`、人物关联记忆计数及回忆次数元数据；新增 `PATCH /api/memory/episodes/{id}` 与 `DELETE /api/memory/episodes/{id}`，支持在详情抽屉中直接标星纪念日、归档或删除记忆。
  - **全站深海观测站主题与防缓存**：统一雾海浅色 / 深海夜幕双主题，侧边栏替换为统一尺寸线性 SVG 图标，并为 `/` 与 `/static/*` 注入 `Cache-Control: no-cache` 响应头，彻底消除更新后的旧样式缓存错乱。
- **在线更新体验与容错加固**：
  - 宿主机更新器 `host_updater.py` 在更新前预检兼容手动重启后 `/healthz` 缺少 `commit` 的场景（更新后健康检查仍严格校验新提交哈希）。
  - WebUI 更新流程新增 `sessionStorage` 持久化任务追踪与后台轮询，容器重启期间自动静默等待恢复，更新完成后自动刷新网页；更新历史表默认精简展示最近 5 条记录及短哈希。
- **表情包本地缓存代拉与夜间反思自动审核**：
  - `AutoStickerReactionPlugin` 采集群图时落盘保存 `image_bytes`，新增 `GET /api/stickers/{id}/image` 优先读取本地缓存并在缺失时无 Referer 代拉回填，彻底解决待审核表情缩略图因 QQ 防盗链/`rkey` 过期不显示的问题。
  - `ReflectionService.run_nightly_reflection()` 新增 `_review_pending_stickers()`，在凌晨反思与手动反思阶段自动调用反思模型（含规则兜底）审核待审表情包、过滤报错截图/二维码噪声并润色中文标签。

## v1.9.2 (2026-11-26)
- **群聊/私聊引用回溯与私聊多轮连续性修复**：
  - `SnowLumaAdapter` 捕获取消丢弃的网关真实 `message_id`（HTTP 回执与 WS Echo 均支持）并写入 `OutboxDelivery.onebot_message_id`；`CompanionPipeline` 按每个实际发送成功的气泡分别写入 `ChatMessage`（保留 `request_id` 关联整轮，同时覆盖搜索过渡语与语音回复），发送失败的气泡不再写入已发言记录。
  - `ChatMessage` 新增 `peer_qq` 与 `request_id` 字段（含幂等迁移 `db/migrations_v1_5.sql`），修复私聊 L1 历史查询丢失机器人上一句及私聊引用机器人回复查不到原文的问题。
- **门卫自学习口径修正与反思隔离/长期记忆修复**：
  - `OutboxDelivery.feedback_status` 默认值改为 `none`，并在迁移中清理升级前缺少 `gatekeeper_action` 的历史挂起记录；`_finalize_cold_drops` 排除 `gatekeeper_action IS NULL`，`_tune_group_thresholds` 仅统计主动插话（`soft_entry`），避免 `direct_pass` 自然结束对话拉高主动接话门槛。
  - 夜间反思改为群聊/私聊分场景独立提取，由程序强制写入 `scene`/`scope` 并校验来源发送者，杜绝私聊线索串入公开画像；增强反思 LLM 与表情打标 JSON 围栏剥离解析并提升 `max_tokens=1200`，为 `MemoryEpisode` 自动补齐 `group_id` 与语义向量 `embedding_json`（兼容非 1536 维向量检索）。
- **表情包发图协议与收图性能优化**：
  - 在 `prompt_builder.py` 公共静态区注入斗图语法与库内高频标签示例，解决自定义人设不触发发图问题。
  - `StickerService.observe_group_image` 改为精确索引查重 + 轻量 `(id, phash)` 扫描，`pick_sticker_for_tag` 下推数据库有界匹配并移除无关标签盲目兜底；`AutoStickerReactionPlugin` 先提交入库再异步后台打标，消除 5 秒超时。

## v1.9.1 (2026-11-26)
- **内存泄漏防护与连接池复用**：
  - `CompanionPipeline._get_group_lock()` 为 `_group_locks` / `_group_generations` / `_group_msg_counters` 增加 `2048` 容量上限，超出时自动淘汰最早的未加锁群组记录。
  - `ModelHubService` 改用持久化 `httpx.AsyncClient` 复用连接池并按请求传入 `timeout`，在应用 `lifespan` 关闭时调用 `aclose()` 优雅释放连接。
  - 修复 `LoginRateLimiter._prune()` / `is_blocked()` 在清理过期 IP 后因 `defaultdict(list)` 再次插入空列表的问题。
- **生产安全性与查询/Schema 加固**：
  - 在 `main.py` 的 `lifespan` 启动流程校验生产环境默认密钥：若 `MASTER_ENCRYPTION_KEY` 或 `JWT_SECRET_KEY` 仍为已知默认值则阻止启动，默认管理员密码打印告警。
  - 显式初始化 `StateStore._event_seq = 0`，消除动态属性依赖。
  - `MemoryService.forget_user_data()` 将时间窗口与 PostgreSQL `JSONB` 包含过滤下推到 SQL 查询中，避免对 `ambient_summaries` 全表扫描。
  - 补全 `db/init.sql` 中 `outbox_deliveries`（`request_id`、`onebot_status`、`status VARCHAR(24)`）与 `usage_metrics`（`source`、`request_id`）缺失字段，并补充回归测试 `tests/test_hardening_fixes.py`。

## v1.9.0 (2026-11-26)
- **群聊拟人化与短链路体验综合修复**：
  - **门卫话题打断衰减与上下文防盲**：`GatekeeperService` 新增同群第三方发言打断检测（`group_last_human`），当热聊窗口（0–60 秒）内有第三方群友发问、发图或引用别人后，自动撤销/惩罚 `0.35` 低门槛并向门卫注入 `[Third-Party Topic Interruption]` 提示；当门卫判定 `other_user` 时同步清理过期个人关注窗口，减少误插话。
  - **异步图片摘要与门卫/L1 图片可见性**：`_gatekeeper_model_scorer` 与 `MemoryService.assemble_context` 不再丢弃纯图片消息，统一通过 `ImageVisionCache` 批量解析 `[图片: 摘要]` 或 `[图片]` 占位；支持群聊静默图片在后台单并发（`Semaphore(1)` + `dHash` 去重）异步生成 15–30 字极简摘要并反写缓存，守住 2GB 节点内存与 Token 预算。
  - **锁外拟人拆泡延迟与 `generation_id` 在途取消**：`MessageDebouncer` 默认窗口调优至 `2.2s` 并新增 `max_wait_seconds=6.0` 上限；主脑多泡发送移至群锁外执行并支持 `0.8–1.8s` 动态打字延迟，期间若同群新消息到来或原消息撤回，通过递增 `generation_id` 立即取消剩余过期泡泡。
  - **去 AI 味、自指锚点与 L1 拆泡原样留档**：主脑静态前缀与默认人设明确禁止脱口秀比喻模板并允许 3–15 字平淡短回，写死「AI/机器人/本名即本人、回复当前发言人统一用“你”」自指锚点；新增带白名单（保护 URL、代码块、列表与 >80 字长回复）的 `format_casual_bubbles()` 去除闲聊句尾句号与外层引号；Bot 回复写入 `ChatMessage` 时改用 `"\n".join(sent_bubbles)` 保留分泡换行，并在 L1 上下文以 `[我(bot_name)]` 逐泡展示。
- **受控自我演化、4D 画像与记忆代谢**：
  - 接入 4D 熟人画像结构化契约（`profile_schema`）、群聊隐式社交反馈回填（`engaged`/`rejected` 自动强化 L3 记忆或生成 48h 表达自纠偏提示）、L3 低价值记忆代谢归档，以及意识海修复（过滤 Bot 自身账号出现在群友图谱与身份列表）。

## v1.8.1 (2026-11-26)
- **在线更新检查与三级自动化更新体系**：
  - 修复 `UpdateService.check_for_updates()` 在 GitHub Release 接口返回 404 回退至 `main` 分支提交时调用未定义 `logger` 导致后台返回 HTTP 500 的缺陷，并补充当容器未注入 `APP_GIT_COMMIT` 时自动向宿主机代理 `/check` 查询当前提交的兜底。
  - **第一级（自动放行）**：在 `ops/updater/host_updater.py` 内置零依赖标准库 Compose YAML 解析器与语义 Diff 判定；当 `docker-compose.yml` 仅调整 `companion-core` 的 `environment`（如 `TZ`）、`mem_limit`、`logging`、`healthcheck`、`restart` 等安全字段且未修改挂载卷、端口、网络、`privileged` 或 `postgres`/`redis` 等其他服务时直接自动放行更新。
  - **第二级（WebUI 看 Diff + TOTP 二次确认放行）**：新增宿主机 `POST /inspect` 与后台 `/api/system/update/inspect`、`/api/system/update/confirm-token` 接口及 WebUI Diff 审查弹窗；修改 `Dockerfile`、受保护 Compose 字段或更新器脚本时返回精确 `git diff` 并绑定 `(to_commit, diff_sha256)` 签发 5 分钟一次性 HMAC 确认令牌（已开启 TOTP 时校验 6 位动态码，未开启时校验管理员密码）。
  - **第三级（凌晨无人值守定时补丁更新）**：在 `CoreScheduler` 与 WebUI 新增可开关的定时自动更新策略（默认关闭、可配置凌晨执行时段如 `04:00`），严格仅对第一级安全变更且同小版本补丁（如 `v1.8.x`）自动拉取更新；涉及第二级受保护变更或跨版本升级时自动去重推送告警/QQ 通知等待人工确认。
  - **更新器自身受控升级**：检测到 `ops/updater/host_updater.py` 变更时先备份旧脚本并使用 `python3 -m py_compile` 校验语法，待 Core 健康检查通过后原子覆盖并通过 `systemd`（`Restart=on-failure` + `ReadWritePaths`）平滑重启生效。

## v1.8.0 (2026-11-26)
- **2GB 生产服务器资源调优与运维安全**：
  - `docker-compose.yml` 新增内存上限（`postgres: 512m`、`companion-core: 448m`、`searxng: 192m`、`redis: 64m`、`caddy: 64m`、`pg-backup: 128m`）、PostgreSQL 参数调优（`shared_buffers=128MB`、`work_mem=4MB`、`max_connections=40`）、Redis `--maxmemory 48mb --maxmemory-policy allkeys-lru`，及全容器 `json-file` 日志轮转（`max-size=10m`, `max-file=3`）。注：若通过在线更新部署，受宿主机保护机制限制（`Dockerfile`、`docker-compose.yml` 为受保护文件），需手动在宿主机同步 Compose 并重建容器。
  - 拆分 `requirements.txt` 与 `requirements-dev.txt`，生产镜像剔除测试依赖。
- **版本化数据库迁移与后端模块化**：
  - `DatabaseManager` 新增带校验和追踪的 `schema_migrations` 迁移表机制（`apply_versioned_migrations`）及 `db/migrations_v1_3.sql`（补充 `admin_users.token_version`）。
  - 从 `brain_service.py` 拆分 `prompt_builder.py` 与 `search_orchestrator.py`，从 `model_hub.py` 拆分 `circuit_breaker.py`；清理后端多处静默 `except Exception: pass` 异常吞没并补充结构化警告/调试日志。
- **前端原生 ES Module 零构建拆分与彻底防 XSS**：
  - 移除所有 `localStorage` JWT 存储，统一采用 `HttpOnly` Cookie + `credentials: 'same-origin'` + `/api/auth/me` 会话恢复 + 服务端 `/api/auth/logout` 撤销令牌版本。
  - 将 `frontend/index.html` 样式与脚本拆分为 `frontend/css/app.css` 与 `frontend/js/*.js`（零 Node/构建链），移除动态 HTML 拼接与内联 `onclick` 字符串拼装，改为原生 DOM 构建与 `data-action` 事件委托，并在运维页新增快照恢复与预检（Dry-Run）入口。

## v1.7.0 (2026-11-26)
- **群聊爆发防抖合批与同群串行互斥**：将 `MessageDebouncer`（默认 `1.5s` 窗口，支持撤回前摘除与停机排空）接入 SnowLuma WebSocket 入站路径（私聊 / `@机器人` / 引用回复立即直通，普通群聊连发自动合批）；在 `CompanionPipeline.process_envelope` 引入按 `group_id` 隔离的异步锁防止同群并发回复乱序或竞态。
- **多模态看图闭环**：将 `MultimodalService` 正式接入主脑流程，仅在 `direct_pass` 强唤醒或已有 dHash/URL 视觉缓存命中时读取图片（支持 GIF 3×3 拼图与缓存反写），避免闲聊图片消耗额外视觉 Token。
- **L3 情景记忆混合检索与快照恢复**：`MemoryService.assemble_context()` 新增基于 PostgreSQL `tsvector` + CJK 二元分词词法 + 向量余弦 + 重要度/时间衰减的 RRF 混合重排（SQL 层面严格维持群/私聊半隔离不变），并在 `main_brain` trace 记录召回条数；新增 `BackupService.verify_and_restore()` 与 `POST /api/ops/backups/restore` 事务级快照校验与恢复接口。

## v1.6.0 (2026-11-26)
- **后端核心缺陷修复与安全加固**：
  - 修复 `CompanionPipeline` 并发请求时直接覆写 `GatekeeperService.soft_entry_threshold` 实例属性导致配置串群竞态的问题，改为按请求参数只读传递。
  - `PluginEventBus` 新增 `emit_background()` 并发受控异步派发（主路径不再被外围插件慢阻塞），并将 `error_log` 与 `SnowLumaAdapter.sent_log` 改为 `deque(maxlen=200)` 防止长跑内存膨胀。
  - 修复 `AutoStickerReactionPlugin` 与 `StickerService.import_manual` 使用受 `PYTHONHASHSEED` 影响的 `hash(url)` 的问题，改为安全下载计算真实 64 位感知哈希 `dHash`（离线或拉取失败时确定性回退至 SHA-256 摘要）。
  - 认证链路加固：引入受信任代理识别（仅环回或私网代理读取 `X-Real-IP` / `X-Forwarded-For`）、基于 Redis/内存降级的异步登录失败限流、按 HTTPS 协议动态下发 `Secure` Cookie，以及 `AdminUser.token_version`（改密与登出即时吊销已签发会话）。
  - OneBot Token 校验改用 `hmac.compare_digest` 防计时侧信道；追踪后台 WebSocket 协程并在 `lifespan` 关闭阶段优雅排空；修复 `host_updater.py` 客户端断连 `BrokenPipeError` 崩溃并增加 `/check` 30 秒 TTL 缓存。
- **统一维护调度、Prompt Cache 调优与门卫全量计费**：
  - 新增持久化幂等调度器 `CoreScheduler`（60 秒唤醒周期），接管 `LifeScheduleService`、每日早间简报、凌晨离线反思及定时备份。
  - 重排 `build_prompt_messages()` 为「静态系统提示词+检索准则 -> Few-shot -> 半静态简报/黑话/L2摘要 -> 动态单轮上下文」结构以稳定前缀缓存命中率。
  - `evaluate_gatekeeper_slot()` 补充提取并记录 `completion_tokens` 与输出费用。

## v1.5.4 (2026-11-26)
- **WebUI 全链路日志与记录时间本地化**：新增 `formatLocalTime()` 辅助函数，修复「全链路追踪」「24h 告警通知」「系统在线更新记录」及「定时自动备份上次执行」直接截取 UTC ISO 字符串或硬编码 `UTC` 后缀导致的慢 8 小时显示问题，统一自动转换为浏览器本地时区展示。
- **后端容器与日程/反思/简报/备份时区统一**：新增 `APP_TIMEZONE`（默认 `Asia/Shanghai`）配置与 `local_now()` 工具函数；在 `docker-compose.yml` 与 `.env.example` 为容器注入 `TZ=Asia/Shanghai`；修复作息状态机 `LifeScheduleService`、离线反思 `ReflectionService`、每日简报 `WebPerceptionService` 及快照备份文件命名原按 UTC 时间/日期计算的问题，并为应用及 Uvicorn 日志补充本地时间戳格式。

## v1.5.3 (2026-11-26)
- **仪表盘今日指标本地零点对齐**：修复 `/api/dashboard/overview` 将 `start_of_today` 固定为 UTC 零点导致本地 `00:00–08:00` 时段「今日 Token 消耗」「语音合成字符」与 `today_spend_usd` 未在零点重置、与柱状图当天桶不一致的问题，统一按 `tz_offset_minutes` 对齐调用方本地零点。
- **生产响应耗时剔除已核查样本**：支持通过 `SystemConfig`（`dashboard/latency`）配置 `excluded_usage_ids` 与 `excluded_alert_ids`，在计算平均耗时、`P95` 与慢响应告警数时排除历史异常样本并在仪表盘展示排除条数提示，同时保持 Token 总量与费用统计不变。

## v1.5.2 (2026-11-25)
- **网页读取（`fetch_webpage`）逐跳重定向 SSRF 防护与独立开关**：
  - 将 `WebPerceptionService.fetch_webpage` 由 `follow_redirects=True` 改为禁用自动跳转并逐跳手动解析 `Location`（最多 5 跳），**每次跳转前均重新调用 `_is_public_http_url` 校验目标地址**，拦截跳转至 `127.0.0.1`、内网网段、云元数据地址或 `file://` 等非公网协议的 SSRF 绕过行为。
  - 新增独立配置项 `WEBPAGE_FETCH_ENABLED`（默认 `true`），可在保留 `SearXNG` / `web_search` 联网搜索的前提下随时单独关闭网页读取工具。
  - 在 `tests/test_autonomous_web_search.py` 补充不安全重定向拦截、安全重定向放行、最大跳转限制及独立开关回归测试。

## v1.5.1 (2026-11-25)
- **群聊话题连续性优化（防断聊）**：
  - **单人注意力窗口渐进护栏**：保留 `max_consecutive_group_turns=4` 作为软收紧起点，在用户个人注意力窗口内从第 `4` 轮起每轮渐进抬高有效阈值（`+0.08/轮`，封顶 `0.90`）并继续交由门卫模型语义评估，放宽注意力窗口硬上限至 `max_attention_group_turns=8`，避免正常追问在第 4 轮后被一刀切静音。
  - **群级话题余温窗口（Group Topic Warmth）**：新增 `group_bot_active:{group_id}` 追踪与 `group_topic_warmth_seconds=180.0` / `group_topic_warmth_floor=0.65` 配置，Bot 回复后 3 分钟内其他群友顺着话题接梗时享有渐进式阈值折让，并向门卫模型注入 `[Recent Group Bot Topic]` 上下文提示。
  - **可观测性与表情包哈希修复**：`pipeline_traces` 的 `gatekeeper` 阶段记录脱敏后的 `reason_code`；修复 `hamming_distance` 在比较 `url_` / `manual_` 前缀等长哈希时抛出 `ValueError` 导致 `auto_sticker_reaction` 插件报错的问题。

## v1.5.0 (2026-11-25)
- **大模型自主联网搜索与独立会话异步转述**：
  - `ModelHubService` 新增 OpenAI 兼容 `tools` / `tool_choice` 与 `tool_calls` 解析支持（兼容 OpenCode Go `deepseek-v4.1-flash` 与 `x-opencode-session` 会话隔离，不支持 `tools` 的接口自动降级重试）。
  - 主脑改由大模型自主判断是否调用 `web_search` / `fetch_webpage` 工具；触发搜索时先即时发送简短过渡语避免聊天卡顿，再在独立 `search:<request_id>` 会话中完成检索、正文读取与自然转述（期间若群聊刷屏自动引用原提问）。
  - `WebPerceptionService` 升级为三级免 API 兜底路由：后台 `web_search` 槽位 → 可选 Docker `searxng` 容器（`--profile search`）→ 内置纯 `httpx` 免费检索兜底，并增加公网网页抓取 SSRF 防护。
  - 链路追踪与运维文档同步更新（`web_search` 追踪标签、`ops/searxng/settings.yml` 与 `docs/OPS_UPDATE_GUIDE.md`）。

## v1.4.4 (2026-11-25)
- **公开仓库与通用人设准备**：将 `persona.json` 替换为通用人设 `echosea_v1`（默认角色名 `回声`），统一 WebUI 侧边栏标题与意识海核心节点标识为 `EchoSea`。
- **默认公开更新源与界面精简**：将 `UPDATE_GITHUB_REPO` 默认值设为 `L-LingYi/echosea`，精简「系统在线更新」卡片标题与模式状态显示，移除「本地仓库模式」等内部阶段文案。
- **仪表盘消耗柱状图优化**：修复按小时统计底部标签高度塌陷导致的柱底错位问题；将按天统计窗口扩展为近 30 天并优化刻度与数值抽样显示。
- **文档完善**：重构 `README.md` 与 `docs/OPS_UPDATE_GUIDE.md`，脱敏现网部署路径并补充环境变量、默认账密与安全配置说明。

## v1.4.3 (2026-11-25)
- **深色模式全面修复**：补齐 `color-scheme: dark`、`.btn.secondary`、`.provider-card`、`.modal-box`、`.seg-bar`、`.progress-track`、`.mobile-bottom-nav`、`tbody tr:hover`、`.toast` 与冷却提示框等深色样式。
- **界面中文化**：将能力槽位、主备路由、接口协议、健康状态、全链路追踪阶段/状态、审核与更新状态等英文技术标识替换为中文名称。
- **总消耗柱状统计**：新增 `/api/dashboard/overview` 的 `usage_series`（支持近 7 天按天与最近 24 小时按小时统计，按本地时区对齐）及仪表盘柱状图。
- **品牌图标升级**：将侧边栏与登录页的「呆」字图标替换为 EchoSea 声波 SVG 图标。

## v1.4.2 (2026-11-25)
- **修复表情包缩略图被裁剪显示不全**：将 `.sticker-thumb` 从 `display: grid` + 固定 `138px` 改为 `200px` Flex 居中容器 + `max-width/max-height: 100%` + `object-fit: contain`，完整展示表情包画面与上下配字，并同步适配深色模式卡片底色。

## v1.4.1 (2026-11-25)
- **深色模式（Dark Mode）**：新增完整深色主题 CSS 变量与侧边栏一键切换按钮，支持自动跟随系统主题并持久化至本地。
- **表情包图库改为推荐外链 + 本地文件导入**：移除易 404 的远程直连下载按钮，改为展示公开图库推荐链接与本地 `.json`/`.jsonl` 文件上传导入（`POST /api/stickers/presets/upload`）。
- **阿里云盘备份自动化与配置向导**：新增后台定时自动备份调度器（支持按每 6h/12h/24h/72h 自动备份、自动清理旧本地快照与失败告警），并在 WebUI 中加入分步接入引导（WebDAV/AList 与 OpenAPI 双模式指引）。
- **文档修复**：同步更新 `README.md` 标题与版本号至 `v1.4.1`。

## v1.4.0 (2026-11-25) — EchoSea（回声海）公开版升级
- **品牌更名**：正式更名为 **EchoSea（回声海）**（保留底层数据库与环境变量向后兼容，升级无痛）。
- **公开表情包预设库（WebUI 按需拉取）**：新增 `GET /api/stickers/presets` 与 `POST /api/stickers/presets/import`，在「表情包图库」内置 `emo-visual-data`、`chinese-meme-description-dataset`、`ChineseBQB` 与自定义 JSON/JSONL 源一键按需拉取（自动去重与标签写入，不撑爆 Git 仓库）。
- **阿里云盘异地备份与自定义路径**：新增 `BackupService` 与完整 WebUI 配置入口，支持「阿里云盘 OpenAPI（OAuth2 授权 / Refresh Token）」「阿里云盘 WebDAV / AList」与「本地快照」三种模式，支持自定义远程目录（如 `/EchoSea/backups`）、一键测试连接与真实快照压缩上传。
- **前端缺失配置全面补全**：
  - 「热点简报与日程」新增**热点渠道源管理**（列表、新增、启停、删除、常用中文源预设）。
  - 「人设与回放评测」新增**新建人设版本**表单与**全局/群聊运行参数**可视化配置（对接 `SystemConfig`）。
  - 「运维、插件与更新」新增**管理员安全设置**（修改密码与 TOTP 二步验证绑定入口）。

## v1.3.6 (2026-11-25)
- **语音合成字符数统计**：在 `/api/dashboard/overview` 与分槽位明细 `by_slot`（`unit: "chars"`）中新增 `today_chars` 与 `total_chars`（统计成功合成的 `cleaned_text` Unicode 字符数），并在仪表盘 TTS KPI 卡片与分槽位表格中以字符数展示语音合成消耗。

## v1.3.5 (2026-11-25)
- **纯 Token 消耗统计**：移除仪表盘 KPI 卡片、槽位明细表及模型编辑器弹窗中的美元费用与预算展示；仪表盘聚焦当日 Token 消耗、窗口期总 Token、输入/输出/缓存 Token 明细及 Prompt Cache 命中率（`daily_budget_usd` 默认设为 `0.0` 即不启用预算限制）。

## v1.3.4 (2026-11-25)
- **TypeSafe AI Jev（`typesafe_systemone`）官方协议适配**：
  - 将门卫判定与健康探针请求体从非标准的 `enum`/`boolean` 切换为官方 TypeSafe System One 的 `choice`（含 `criteria` 映射）与 `noul` 原语。
  - 更新 `_parse_jev_response()` 以解析官方 `answers.target.choice`、`confidence` 与 `answers.should_chime_in.noul` 字段（同时保留向后兼容）。
  - 规范化 System One 接口 URL 拼接，确保 `https://api.typesafe.ai` 与 OpenCode Zen `https://opencode.ai/zen/v1` 均可正确解析，避免重复 `/v1`。
- **智能故障转移熔断器与自动恢复**：
  - 为所有能力槽位（`chat_complete` 与 `evaluate_gatekeeper_slot`）接入错误感知冷却路由：遇到 HTTP `429`/`402` 配额耗尽时立即将 `primary` 置入冷却期，后续流量以 0ms 延迟直接路由至 `fallback`。
  - 支持解析 `Retry-After` 响应头、`extra_config.quota_cooldown_seconds`（默认 1 小时起并指数退避至最高 6 小时）以及 `extra_config.quota_reset_utc_hour`（适配每日定时重置的免费额度）。
  - 半开自动恢复：冷却期结束后，下一次请求自动探测 `primary`，返回 HTTP 200 即无缝恢复主路。
  - 新增 `POST /api/providers/{id}/reset-cooldown` 接口与 WebUI 冷却状态徽章、一键「恢复主路」按钮。

## v1.3.3 (2026-11-25)（全量累计 Git 发布包）
### 新增
- **随时间衰减的单人专注关注度（Time-Decaying Attention Window）**：
  - 群友通过 `@机器人`、直呼小名或引用机器人进行强唤醒后，系统按 `(群号, QQ号)` 锁定关注度：**0–60 秒（1 分钟）热聊期**门槛降至 `0.35`（后续搭话无需每次 `@` 或引用）；**60–240 秒（1–4 分钟）衰减期**门槛平滑线性回升至 `0.78`；超过 4 分钟自然归零。
  - 若期间该群友 `@他人`、引用他人消息或说出「好了 / 没事了 / 退下」等结束语，关注度立即清零；同群其他人的聊天完全不受干扰。

### 变更
- **分层超时策略**：`direct_pass`（直接呼唤/私聊）绝不丢弃、超理想耗时仅仪表盘告警；门卫设置 18 秒安全降级上限（防 120 秒死等并记告警）；仅对严重过时的主动插嘴 `soft_entry`（耗时 ≥35 秒且已被新消息刷过 ≥5 条）执行静默放弃。

## v1.3.0 – v1.3.2 (2026-11-25)（已全部包含在本全量包内）
- 非阻塞 WS 派发、智能按需引用、门卫最近 5 条上下文归属感知、主脑 `[发言人归属锚点]`、机器人自身回复入库 L1、表情包语境自动打标、慢响应仪表盘告警与 WebUI 全面视觉精修。

## v1.2.0 (2026-11-25)
- 管理后台新增「系统在线更新」，支持检查受控 Git 更新源、安装版本和查看审计记录。
- 独立宿主机服务使用 HMAC-SHA256、60 秒有效期和持久任务去重。业务容器只访问签名接口。
- 更新前备份 PostgreSQL 并保留旧镜像。健康检测核对实际运行提交，失败时恢复上一提交和旧镜像。
- 保留现网 SnowLuma 令牌、网络覆盖配置和豆包 V3 合成。新增 PostgreSQL 更新审计表。

## v1.1.1 (2026-11-25)
- 合并「记忆意识海」菜单，增加 HTML 转义和模型路由 PATCH 编辑，保留未修改的模型额外配置。
- 按合成、提交及受理记录语音状态。现网 PostgreSQL 迁移保留完整脚本执行。

## v1.1.0 (2026-11-25)
### 修复（基于线上运行诊断 `20261125`）
- **数据库 Schema 对齐与老库无损迁移**：在 `db/init.sql` 补齐 `memory_episodes.embedding_json` 字段，新增幂等迁移脚本 `db/migrations_v1_1.sql` 并在 PostgreSQL 启动时自动安全执行，彻底消除新老库字段差异。
- **探针流量与生产指标彻底隔离**：为 `usage_metrics` 新增 `source`（`production` / `probe` / `sandbox` / `reflection`）字段；仪表盘延迟、P95 TTFT 与统计指标自动排除健康探针样本，并在真实调用成功时自动刷新 `last_health_status = 'healthy'`（解决模型探针长期显示 `unknown` 的问题）。
- **TTS 合成与 OneBot 受理状态拆分**：在 `tts_deliveries` 中拆分 `synthesis_status`（音频合成）与 `onebot_status`（OneBot 受理回执），并关联 `request_id` 与 `onebot_echo`。

### 新增
- **统一 `request_id` 全链路脱敏追踪**：新增 `pipeline_traces` 表与 `/api/dashboard/traces` 接口，用同一 `request_id` 串联 `inbound -> gatekeeper -> main_brain -> tts -> onebot` 各阶段耗时与状态，运维日志绝不打印聊天正文。
- **TypeSafe AI Jev 原生门卫协议支持**：在模型总控中心新增 `typesafe_systemone` 协议（原生调用 `POST /v1/systemone` 的 `state` + `questions` 结构并解析校准概率），同时将 `gatekeeper` 槽位正式接入主链路（支持 OpenAI 兼容小模型作为备用路由）。
- **门卫与语音意图标注回归评测**：新增 `POST /api/persona/sandbox/benchmark`，支持使用标注群聊样本批量统计误接（FP）、漏接（FN）与语音意图误判率。
- **意识海（Consciousness Sea）记忆可视化图谱**：新增 `GET /api/memory/graph` 与 WebUI 交互式星海力导向图，直观呈现 L5 自我核心、群聊域、L4 熟人卡、L2 边缘旁听、L3 群情景与私聊半隔离边界、L4 群黑话的关联脉络。
- **WebUI 全面美化与手机端适配**：新增移动端顶部栏、抽屉菜单、底部快捷导航栏、响应式 2×2 KPI 卡片、横向滚动表格与触控手势支持。
