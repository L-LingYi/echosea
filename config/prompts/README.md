# 认知提示词

这些 Markdown 文件会在运行时传给模型。修改前先核对调用方使用的变量和返回格式。

| 模板 | 职责 |
| --- | --- |
| [subconscious.md](subconscious.md) | 判断消息指向、当前状态和互动意图 |
| [speaker.md](speaker.md) | 将意图组织为对话气泡，控制语气和表达边界 |
| [feedback.md](feedback.md) | 观察对方反应，整理互动反馈 |
| [dreamer.md](dreamer.md) | 从对话整理记忆、证据及后续变化 |
| [world_sense.md](world_sense.md) | 从外部内容中选择和提炼见闻 |

[PromptLoader](../../src/echosea/cognition/prompt_loader.py) 从 UTF-8 文件读取模板，用调用方提供的值替换形如 `{name}` 的占位符。未提供的变量会保留原样。需要修改长提示时请保留模板与业务代码的分工。

调整名称、外号或人设锚点时，先查看 [models.yaml](../models.yaml) 的 `persona` 部分。修改决策和记忆相关模板后，在仓库根目录运行 `python -m pytest -q`，再用虚构的群聊、私聊和同名人物验证记忆出处和回复边界。

[项目首页](../../README.md) · [控制台指南](../../docs/console.md)
