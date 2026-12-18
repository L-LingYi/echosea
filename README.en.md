# EchoSea

A self-hosted QQ chat companion built with Python and OneBot v11. It can join a conversation, react with an emoji, or stay quiet. The web console shows the message, decision and response side by side.

[中文](README.md) · [Console guide (Chinese)](docs/console.md) · [Deployment (Chinese)](deploy/CUTOVER.md) · [MIT license](LICENSE)

![EchoSea desktop console with channel mood, energy and recent decisions](docs/images/pulse.png)

## Try the console locally

With Node.js 20+ and npm installed, run the following commands. The demo uses fictional conversations on your computer and requires no QQ login, database or API keys.

```bash
git clone https://github.com/L-LingYi/echosea.git
cd echosea/web
npm ci
npm run demo
```

Open [the local demo](http://127.0.0.1:4178) and enter `demo`. The interface is in Chinese. Press **1** for the live feed, **2** for people and memories, **3** for stickers and **4** for personality proposals. Configuration and writes are disabled in the demo. Stop it with Ctrl+C.

## What to explore

- **Conversation timing.** A daily rhythm, social energy and recent context shape how the companion responds. Filter the feed by speech, silence or lightweight reactions.
- **People and memories.** Review aliases, recent interests and evidence. Overnight consolidation turns conversation history into memories and proposed personality changes.
- **Operator controls.** Inspect token usage, adjust model routing and review proposals. Optional integrations include vision, voice and web search.

![Fictional profile and people list](docs/images/people.png)

## Run the service

Use Python 3.11+, a compatible OneBot v11 HTTP and WebSocket gateway, and a model provider. For persistence, prepare PostgreSQL with pgvector and Redis. The included Compose file references existing external networks. Adapt these and the hostnames in [the environment template](.env.example) before starting.

Start with `ECHOSEA_SHADOW_MODE=true`, a private `ECHOSEA_UI_TOKEN` and a dedicated test channel. Set `ECHOSEA_AUTO_APPROVE_PROPOSALS=false` for manual review. Keep port 8093 private. Memories can be retrieved across channels, including private conversations. Review data sharing with participants and model providers before connecting live accounts.

From the repository root, run the tests in a virtual environment.

```bash
python -m pip install -e ".[runtime,dev]"
python -m pytest -q
```

[Report a bug](https://github.com/L-LingYi/echosea/issues) with reproducible steps and redacted examples. Please omit tokens, real identifiers and private messages.
