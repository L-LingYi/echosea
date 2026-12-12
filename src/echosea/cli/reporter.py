"""Report printer and capture gateway for CLI replay runs."""

from dataclasses import dataclass

from echosea.ports.gateway import OutgoingBubble


class CaptureGateway:
    def __init__(self) -> None:
        self.bubbles: list[OutgoingBubble] = []

    async def send_bubble(self, bubble: OutgoingBubble) -> str:
        self.bubbles.append(bubble)
        return f"gw-{len(self.bubbles)}"

    async def send_reaction(self, channel_id: str, target_event_id: str, emoji: str) -> None:
        pass


@dataclass
class ScenarioOutcome:
    scenario_id: str
    title: str
    passed: bool
    monologue: str
    state_summary: str
    bubbles: list[str]
    feedback_summary: str
    detail: str = ""


def print_report(outcomes: list[ScenarioOutcome]) -> None:
    passed = sum(1 for o in outcomes if o.passed)
    print(f"\n=== EchoSea v3 高考卷回放报告 ({passed}/{len(outcomes)} PASS) ===\n")
    for o in outcomes:
        tag = "PASS" if o.passed else "FAIL"
        print(f"[{tag}] {o.scenario_id} {o.title}")
        print(f"  内心独白: {o.monologue}")
        print(f"  状态硬控: {o.state_summary}")
        print(f"  最终气泡: {o.bubbles if o.bubbles else '(保持沉默)'}")
        print(f"  反馈归因: {o.feedback_summary}")
        if o.detail:
            print(f"  决策细节: {o.detail}")
        print()
