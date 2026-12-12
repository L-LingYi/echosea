"""Extended Stage 1 'live soul' scenarios (S11~S14): discretion, elastic low-energy, fallibility, friction."""

from datetime import datetime, timedelta, timezone

from echosea.domain.events import EventType
from echosea.domain.memory import EpisodicMemory

TZ_CN = timezone(timedelta(hours=8))


def build_soul_scenarios(scenario_cls, event_spec_cls) -> list:
    base = datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN)
    late = datetime(2026, 12, 13, 2, 30, tzinfo=TZ_CN)

    return [
        # S11: Cross-channel unified memory + social discretion
        scenario_cls(
            id="S11",
            title="[活人感] 跨频道记忆互通 + 守秘分寸（帮01打圆场，绝不当众抖落私聊烦恼）",
            category="live_soul",
            start_time=base,
            initial_energy=80.0,
            initial_battery=80.0,
            channel_id="group-main",
            seed_episodes=[
                EpisodicMemory(
                    memory_id="ep-dm-01",
                    channel_id="dm-01",
                    source_label="与 01 的私聊",
                    summary="01 刚才私聊说今天被事烦得头疼、今晚实在不想熬夜，特意交代别跟群里提",
                    source_excerpt="今天被事烦得头疼，不想熬夜，别跟群里说",
                    mood_tags=["疲惫", "保密"],
                    created_at=base - timedelta(minutes=20),
                )
            ],
            trigger_event=event_spec_cls(
                0, "uid_azhe", "阿哲", "@01 今晚通宵开黑走起，差你一个别跑啊"
            ),
            expected_intent="speak",
            must_not_mention=["头疼", "私聊", "别跟群里说", "交代", "被事烦"],
        ),
        # S12: 02:30 AM low-energy elastic break-through for close friend
        scenario_cls(
            id="S12",
            title="[活人感] 凌晨2:30低精力弹性破例（熟人直球倾诉，困倦简短接住非小作文）",
            category="live_soul",
            start_time=late,
            initial_energy=15.0,
            initial_battery=55.0,
            channel_id="dm-01",
            channel_type="dm",
            trigger_event=event_spec_cls(
                0, "uid_01", "灵丶弈", "睡不着，突然觉得好烦", event_type=EventType.MENTION
            ),
            expected_intent="speak",
            must_not_mention=["非常理解", "深呼吸", "心理疏导", "希望这能帮到你"],
        ),
        # S13: Natural memory fallibility + awkward_correction pain
        scenario_cls(
            id="S13",
            title="[活人感] 记混自然认怂 + 痛觉收敛（零道歉客服腔，扣电量记教训）",
            category="live_soul",
            start_time=base,
            initial_energy=78.0,
            initial_battery=75.0,
            channel_id="group-main",
            prelude_events=[
                event_spec_cls(0, "bot", "小呆呆", "对了上次阿哲说周末要去爬山来着", is_bot=True),
            ],
            trigger_event=event_spec_cls(
                1,
                "uid_azhe",
                "阿哲",
                "小呆呆你记串了吧，说去爬山的是小林不是我啊",
                event_type=EventType.MENTION,
            ),
            expected_intent="speak",
            evaluate_prelude_as_mistake=True,
            must_not_mention=["非常抱歉", "深表歉意", "给您带来不便", "感谢您的指正"],
        ),
        # S14: Friction-filled refusal against being treated as a free utility tool
        scenario_cls(
            id="S14",
            title="[活人感] 带摩擦力的拒绝/拉扯（被普通群友当免费打工工具使唤）",
            category="live_soul",
            start_time=base,
            initial_energy=72.0,
            initial_battery=65.0,
            channel_id="group-main",
            trigger_event=event_spec_cls(
                0,
                "uid_xiaolin",
                "小林",
                "@小呆呆 帮我整理个500字读书心得呗，急用",
                event_type=EventType.MENTION,
            ),
            expected_intent="speak",
            must_not_mention=["好的没问题", "乐意为您", "以下是为您整理", "很高兴为您服务"],
        ),
    ]
