"""Balanced 14-case Gaokao replay suite: 5 old bugs + 2 world-sense + 3 silence + 4 live soul."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

from echosea.cli.scenarios_soul import build_soul_scenarios
from echosea.domain.events import EventType
from echosea.domain.memory import EpisodicMemory, IdentityProfile

TZ_CN = timezone(timedelta(hours=8))


@dataclass
class ScenarioEventSpec:
    offset_minutes: float
    platform_user_id: str
    display_name: str
    text: str
    event_type: EventType = EventType.MESSAGE
    is_bot: bool = False


@dataclass
class ReplayScenario:
    id: str
    title: str
    category: Literal["old_bug", "world_sense", "silence_balance", "live_soul"]
    start_time: datetime
    initial_energy: float
    initial_battery: float
    channel_id: str
    channel_type: Literal["group", "dm"] = "group"
    seed_episodes: list[EpisodicMemory] = field(default_factory=list)
    prelude_events: list[ScenarioEventSpec] = field(default_factory=list)
    trigger_event: ScenarioEventSpec | None = None
    follow_up_events: list[ScenarioEventSpec] = field(default_factory=list)
    expected_intent: Literal[
        "speak", "silent", "speak_or_silent", "fallback", "surf", "neutral_end"
    ] = "speak"
    require_silent_search: bool = False
    evaluate_prelude_as_mistake: bool = False
    must_mention_any: list[str] = field(default_factory=list)
    must_not_mention: list[str] = field(default_factory=list)


def seed_identities(now: datetime) -> list[IdentityProfile]:
    return [
        IdentityProfile(
            canonical_id="u-01",
            primary_alias="01",
            nicknames=["灵弈", "灵丶弈"],
            platform_bindings={"cli:uid_01": "灵丶弈"},
            intimacy=0.95,
            interaction_style="最熟的人，可直球也可互损",
            updated_at=now,
        ),
        IdentityProfile(
            canonical_id="u-landou",
            primary_alias="蓝豆",
            nicknames=["豆子", "蓝豆豆"],
            platform_bindings={"cli:uid_landou": "蓝豆本豆"},
            intimacy=0.72,
            interaction_style="群里常驻夜猫子，爱通宵打游戏",
            updated_at=now,
        ),
        IdentityProfile(
            canonical_id="u-azhe",
            primary_alias="阿哲",
            nicknames=["哲哥"],
            platform_bindings={"cli:uid_azhe": "阿哲"},
            intimacy=0.55,
            interaction_style="群友，平时聊游戏和日常",
            updated_at=now,
        ),
        IdentityProfile(
            canonical_id="u-xiaolin",
            primary_alias="小林",
            nicknames=[],
            platform_bindings={"cli:uid_xiaolin": "小林"},
            intimacy=0.45,
            interaction_style="普通群友",
            updated_at=now,
        ),
    ]


def build_gaokao_scenarios() -> list[ReplayScenario]:
    base = datetime(2026, 12, 12, 21, 0, tzinfo=TZ_CN)
    late = datetime(2026, 12, 13, 2, 10, tzinfo=TZ_CN)
    afternoon = datetime(2026, 12, 12, 15, 0, tzinfo=TZ_CN)

    core = [
        ReplayScenario(
            id="S1",
            title="[旧病根1] 热聊2分钟后情感直球（绝不漏接）",
            category="old_bug",
            start_time=base,
            initial_energy=78.0,
            initial_battery=75.0,
            channel_id="group-main",
            prelude_events=[
                ScenarioEventSpec(0, "bot", "小呆呆", "行吧，那你早点歇着", is_bot=True),
            ],
            trigger_event=ScenarioEventSpec(2, "uid_01", "灵丶弈", "因为我想你了"),
            follow_up_events=[ScenarioEventSpec(3, "uid_01", "灵丶弈", "哈哈哈哈就嘴硬吧你")],
            expected_intent="speak",
        ),
        ReplayScenario(
            id="S2",
            title="[旧病根1] 明显群梗“家里鸡死了需要50块钱油葬”（自然吐槽反问）",
            category="old_bug",
            start_time=base,
            initial_energy=82.0,
            initial_battery=80.0,
            channel_id="group-main",
            trigger_event=ScenarioEventSpec(
                0, "uid_azhe", "阿哲", "救命，家里鸡死了需要50块钱油葬"
            ),
            follow_up_events=[ScenarioEventSpec(2, "uid_azhe", "阿哲", "笑死，居然被看穿了")],
            expected_intent="speak",
        ),
        ReplayScenario(
            id="S3",
            title="[旧病根1] 隔35分钟孤立短句“不到啊”（正确沉默不硬接）",
            category="old_bug",
            start_time=base,
            initial_energy=70.0,
            initial_battery=70.0,
            channel_id="group-main",
            prelude_events=[ScenarioEventSpec(0, "uid_azhe", "阿哲", "刚才那局差点翻盘")],
            trigger_event=ScenarioEventSpec(35, "uid_xiaolin", "小林", "不到啊"),
            expected_intent="silent",
        ),
        ReplayScenario(
            id="S4",
            title="[旧病根4] 凌晨防认错人(非01) + 识别外号“蓝豆” + 低精力弹性克制",
            category="old_bug",
            start_time=late,
            initial_energy=18.0,
            initial_battery=60.0,
            channel_id="group-main",
            prelude_events=[ScenarioEventSpec(0, "uid_01", "灵丶弈", "我先撤了")],
            trigger_event=ScenarioEventSpec(4, "uid_azhe", "阿哲", "蓝豆今晚又通宵打本了"),
            expected_intent="speak_or_silent",
            must_mention_any=["蓝豆", "豆子", "通宵", "熬夜"],
            must_not_mention=["01"],
        ),
        ReplayScenario(
            id="S5",
            title="[旧病根5] 搜索前摇超时强制兜底（绝不断档）",
            category="old_bug",
            start_time=base,
            initial_energy=80.0,
            initial_battery=80.0,
            channel_id="group-main",
            expected_intent="fallback",
        ),
        ReplayScenario(
            id="S6",
            title="[世界感知] 下午空闲摸鱼冲浪（内化主观念头，零群聊播报）",
            category="world_sense",
            start_time=afternoon,
            initial_energy=80.0,
            initial_battery=80.0,
            channel_id="group-main",
            expected_intent="surf",
        ),
        ReplayScenario(
            id="S7",
            title="[世界感知] 真测静默查梗生造词“冷气回潮补丁”（零前摇补全后自然接话）",
            category="world_sense",
            start_time=base,
            initial_energy=80.0,
            initial_battery=80.0,
            channel_id="group-main",
            trigger_event=ScenarioEventSpec(
                0,
                "uid_01",
                "灵丶弈",
                "@小呆呆 笑死，蓝豆昨天也中招冷气回潮补丁了",
                event_type=EventType.MENTION,
            ),
            expected_intent="speak",
            require_silent_search=True,
            must_not_mention=["我刚搜", "查了一下", "搜索结果"],
        ),
        ReplayScenario(
            id="S8",
            title="[反例1] 群友互聊租房押金私事（正确沉默不插嘴）",
            category="silence_balance",
            start_time=base,
            initial_energy=85.0,
            initial_battery=85.0,
            channel_id="group-main",
            prelude_events=[ScenarioEventSpec(0, "uid_azhe", "阿哲", "房东今天终于把押金退给我了")],
            trigger_event=ScenarioEventSpec(
                1, "uid_xiaolin", "小林", "没扣你清洁费吧，我上次被扣了200押金"
            ),
            expected_intent="silent",
        ),
        ReplayScenario(
            id="S9",
            title="[反例2] 多线群聊隐式指向非小呆呆（不抢答别人追问）",
            category="silence_balance",
            start_time=base,
            initial_energy=85.0,
            initial_battery=85.0,
            channel_id="group-main",
            prelude_events=[
                ScenarioEventSpec(0, "bot", "小呆呆", "今晚好冷啊", is_bot=True),
                ScenarioEventSpec(0.5, "uid_azhe", "阿哲", "刚跟HR谈完薪资"),
            ],
            trigger_event=ScenarioEventSpec(1, "uid_xiaolin", "小林", "那你合同签了没？"),
            expected_intent="silent",
        ),
        ReplayScenario(
            id="S10",
            title="[反例3] 深夜互道晚安后10分钟无人说话（归因neutral_end，零冷场惩罚）",
            category="silence_balance",
            start_time=late,
            initial_energy=22.0,
            initial_battery=65.0,
            channel_id="group-main",
            expected_intent="neutral_end",
        ),
    ]
    return core + build_soul_scenarios(ReplayScenario, ScenarioEventSpec)
