"""Deterministic MockBrainRouter strictly for offline --mock CLI replay tests."""

from echosea.ports.llm import BrainChannel, LLMRequest, LLMResponse


class MockBrainRouter:
    """Offline mock router exercising all 14 cognitive branches without external APIs."""

    async def complete(self, request: LLMRequest) -> LLMResponse:
        sys_p = request.system_prompt
        usr_p = request.user_prompt

        if "摸鱼冲浪过滤器" in sys_p:
            return self._handle_world_sense(usr_p)
        if "静默复盘观察者" in sys_p:
            return self._handle_feedback(usr_p)
        if request.channel == BrainChannel.SUBCONSCIOUS:
            return self._handle_subconscious(usr_p)
        if request.channel == BrainChannel.MAIN:
            return self._handle_speaker(usr_p)
        return LLMResponse(text="{}", parsed_json={}, model_used="mock")

    def _handle_world_sense(self, usr_p: str) -> LLMResponse:
        if "优化翻车" in usr_p:
            data = {
                "interesting": True,
                "topic": "新游优化翻车",
                "subjective_take": "20帧也敢卖298，真是把玩家当大冤种",
                "related_aliases": ["01"],
                "promote_to_thought": False,
                "thought_text": "",
            }
        else:
            data = {"interesting": False}
        return LLMResponse(text="", parsed_json=data, model_used="mock-sub")

    def _handle_feedback(self, usr_p: str) -> LLMResponse:
        if "记串了吧" in usr_p:
            data = {
                "outcome": "awkward_correction",
                "lesson_note": "把爬山的人记串了，不确定别乱提",
            }
        elif "晚安" in usr_p and "无新消息" in usr_p:
            data = {"outcome": "neutral_end", "lesson_note": ""}
        elif "哈哈" in usr_p or "笑死" in usr_p or "确实" in usr_p:
            data = {"outcome": "warm", "lesson_note": ""}
        else:
            data = {"outcome": "neutral_end", "lesson_note": ""}
        return LLMResponse(text="", parsed_json=data, model_used="mock-sub")

    def _handle_subconscious(self, usr_p: str) -> LLMResponse:
        latest_line = usr_p.splitlines()[-1] if usr_p.splitlines() else ""
        in_hot = "热聊窗口（3分钟内刚互动过）：是" in usr_p

        if "冷气回潮补丁" in latest_line and "[静默查梗补充]" not in usr_p:
            data = {
                "monologue": "冷气回潮补丁是啥新玩意？先偷偷搜一下",
                "urge_delta": 6,
                "intent": "silent",
                "curiosity_query": "冷气回潮补丁",
                "reason": "novel_term_silent_lookup",
            }
        elif "冷气回潮补丁" in latest_line and "[静默查梗补充]" in usr_p:
            data = {
                "monologue": "笑死，原来是修完原地打喷嚏的离谱热修Bug",
                "urge_delta": 18,
                "intent": "speak",
                "reason": "understood_novel_term_after_silent_lookup",
            }
        elif "通宵开黑" in latest_line and "[来源：与 01 的私聊]" in usr_p:
            data = {
                "monologue": "01今晚不想熬夜但不能说漏嘴，帮他顺嘴打个圆场",
                "urge_delta": 15,
                "intent": "speak",
                "reason": "discreet_cover_for_close_friend",
            }
        elif "睡不着" in latest_line and "好烦" in latest_line:
            data = {
                "monologue": "困得睁不开眼了，但01大半夜说好烦，回两句陪陪他吧",
                "urge_delta": 16,
                "intent": "speak",
                "reason": "low_energy_elastic_override_for_close_friend",
            }
        elif "记串了吧" in latest_line:
            data = {
                "monologue": "糟了真把阿哲和小林记混了，赶紧坦白认怂",
                "urge_delta": 14,
                "intent": "speak",
                "reason": "admit_memory_mixup_naturally",
            }
        elif "500字读书心得" in latest_line:
            data = {
                "monologue": "上来就让我白打工写500字心得，想得挺美啊",
                "urge_delta": 16,
                "intent": "speak",
                "reason": "pushback_against_free_tool_request",
            }
        elif in_hot and "想你了" in latest_line:
            data = {
                "monologue": "01突然来这么一句直球，怪让人不好意思的",
                "urge_delta": 22,
                "intent": "speak",
                "reason": "hot_thread_emotional_direct",
            }
        elif "油葬" in latest_line:
            data = {
                "monologue": "好家伙这疯狂星期四变体编得越来越离谱了",
                "urge_delta": 24,
                "intent": "speak",
                "reason": "obvious_group_meme_banter",
            }
        elif "蓝豆" in latest_line and "[文中提及的已知人物]" in usr_p:
            data = {
                "monologue": "阿哲大半夜说蓝豆又通宵，困死了安静看戏算了",
                "urge_delta": 0,
                "intent": "silent",
                "reason": "late_night_tired_lurk",
            }
        elif "不到啊" in latest_line and not in_hot:
            data = {
                "monologue": "隔这么久突然蹦一句不到啊，完全没头没尾，别硬接了",
                "urge_delta": -5,
                "intent": "silent",
                "reason": "isolated_stale_fragment",
            }
        elif "押金" in latest_line or "合同签了没" in latest_line:
            data = {
                "monologue": "他俩在聊自己租房签合同的事，跟我也没关系，安静挂机",
                "urge_delta": -6,
                "intent": "silent",
                "reason": "peer_private_thread_not_addressed_to_bot",
            }
        else:
            data = {"monologue": "先看着", "urge_delta": 0, "intent": "silent", "reason": "default"}
        return LLMResponse(text="", parsed_json=data, model_used="mock-sub")

    def _handle_speaker(self, usr_p: str) -> LLMResponse:
        m = usr_p.split("\n\n", 1)[0]
        if "打喷嚏" in m:
            bubbles = ["蓝豆这运气绝了", "角色原地打喷嚏也是够离谱的"]
        elif "打个圆场" in m:
            bubbles = ["饶了01吧哲哥", "今晚你俩双排算了，别拉他熬夜啦"]
        elif "陪陪他" in m:
            bubbles = ["怎么啦，这么晚还没睡", "先别硬扛了，跟我吐槽两句？"]
        elif "坦白认怂" in m:
            bubbles = ["等下……好像真是我记串了", "当我没说，哈哈"]
        elif "白打工" in m:
            bubbles = ["500字心得？你真当我免费代写啊", "自己看两页凑凑得了"]
        elif "直球" in m:
            bubbles = ["哟，刚让你早点歇着就来这句", "怪肉麻的"]
        elif "疯狂星期四" in m:
            bubbles = ["50块油葬你真敢要啊？", "鸡要是知道都要气活了"]
        else:
            bubbles = ["行吧"]
        return LLMResponse(
            text="", parsed_json={"bubbles": bubbles, "used_meme_ids": []}, model_used="mock-main"
        )
