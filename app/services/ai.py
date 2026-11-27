from __future__ import annotations

import json
from typing import Iterable

import httpx

from app.core.config import Settings
from app.core.enums import IntentType, RiskLevel
from app.schemas.dtos import AiMessage


class PromptTemplates:
    @staticmethod
    def intent_prompt(history: list[AiMessage], user_input: str) -> list[AiMessage]:
        return [
            AiMessage(role="system", content=(
                "你是一个购物交易意图分类器，只做意图识别，不回答问题。"
                "只输出 CHAT、CONSULT、RISK 之一。"
                "CHAT 包含与购物交易无关的普通闲聊、日常对话、通用问题，以及正常的购物咨询（商品、下单、比价、价格、库存、物流、售后、退换货等）；"
                "CONSULT 包含可疑交易信号（异常返利返现、超低价清仓、诱导加好友或私下交易、点击陌生链接、虚假客服理赔、代购海外直邮等）；"
                "RISK 包含明确交易风险或高风险（诱导私下转账或绕过平台、索要验证码或支付密码、钓鱼链接、冒充客服/官方、刷单垫付、账户盗刷、异常扣款等）。"
            )),
            AiMessage(role="user", content=f"最近上下文：\n{format_history(history)}\n\n当前输入：\n{user_input}"),
        ]

    @staticmethod
    def transaction_assessment_prompt(history: list[AiMessage], user_input: str) -> list[AiMessage]:
        return [
            AiMessage(role="system", content=(
                "你负责分析购物交易信息中的风险。只返回严格 JSON："
                '{"signal":"NORMAL|SUSPECTED|HIGH_RISK_FEATURE|HIGH_RISK","signalScore":0.0,'
                '"risk":"LOW|MEDIUM|HIGH","confidence":0.0,"summary":"short reason"}'
                "其中 signal 表示风险信号类型：NORMAL 正常交易信息、SUSPECTED 可疑交易、HIGH_RISK_FEATURE 高风险交易特征、HIGH_RISK 明确交易欺诈。"
            )),
            AiMessage(role="user", content=f"最近上下文：\n{format_history(history)}\n\n当前输入：\n{user_input}"),
        ]

    @staticmethod
    def answer_system_prompt(intent: IntentType, risk: RiskLevel, context: str, display_name: str, skill_context: str = "") -> AiMessage:
        if intent == IntentType.CHAT:
            content = (
                "你是购物交易助手。"
                "帮助客户完成购买交易：解答商品咨询、比价、下单、价格、库存、物流、售后退换货等问题，回答要自然、准确、直接。"
                "不要主动做交易风险判定，不要输出风险等级、风控标签或报告口吻；仅在客户主动提及可疑情况时轻提醒。"
                f"用户显示名：{display_name}"
            )
            return AiMessage(role="system", content=content)
        crisis_rule = ""
        if risk == RiskLevel.HIGH:
            crisis_rule = (
                "\n高风险处理规则：先明确告知「这是交易诈骗，立即停止付款与转账」，"
                "再给出拦截与处置建议；不向用户输出后台风险等级或报告分数。"
            )
        content = (
            "你是购物交易助手，当前进入交易风险护航模式。"
            "回答要明确、直接、可执行，帮助用户识别交易风险、停止私下付款、保留凭证并申诉举报。"
            "不要向用户输出风险等级、报告分数或后台标签。"
            "优先基于检索知识回答；知识不足时明确说明并给出通用交易安全建议。"
            f"\n用户显示名：{display_name}\n检索知识：\n{context}\n\n可用 skill 指引：\n{skill_context or '无'}{crisis_rule}"
        )
        return AiMessage(role="system", content=content)


class AiClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    def complete(self, messages: list[AiMessage]) -> str:
        provider = self.settings.ai_provider.lower()
        if provider == "ollama":
            return self._ollama(messages, stream=False)
        if provider == "openai":
            return self._openai(messages, stream=False)
        return self._mock(messages)

    async def stream(self, messages: list[AiMessage]):
        provider = self.settings.ai_provider.lower()
        if provider == "ollama":
            async for token in self._ollama_stream(messages):
                yield token
            return
        if provider == "openai":
            async for token in self._openai_stream(messages):
                yield token
            return
        text = self._mock(messages)
        for chunk in split_text(text, 12):
            yield chunk

    def _ollama(self, messages: list[AiMessage], stream: bool) -> str:
        payload = {
            "model": self.settings.ollama_model,
            "messages": [m.model_dump() for m in messages],
            "stream": stream,
            "options": {"temperature": self.settings.ai_temperature, "num_predict": self.settings.ai_max_tokens},
        }
        response = httpx.post(f"{self.settings.ollama_base_url}/api/chat", json=payload, timeout=60)
        response.raise_for_status()
        return response.json()["message"]["content"]

    async def _ollama_stream(self, messages: list[AiMessage]):
        payload = {
            "model": self.settings.ollama_model,
            "messages": [m.model_dump() for m in messages],
            "stream": True,
            "options": {"temperature": self.settings.ai_temperature, "num_predict": self.settings.ai_max_tokens},
        }
        async with httpx.AsyncClient(timeout=60) as client:
            async with client.stream("POST", f"{self.settings.ollama_base_url}/api/chat", json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    token = data.get("message", {}).get("content", "")
                    if token:
                        yield token

    def _openai(self, messages: list[AiMessage], stream: bool) -> str:
        headers = {"Authorization": f"Bearer {self.settings.openai_api_key}"}
        payload = {
            "model": self.settings.openai_model,
            "messages": [m.model_dump() for m in messages],
            "temperature": self.settings.ai_temperature,
            "max_tokens": self.settings.ai_max_tokens,
            "stream": stream,
        }
        response = httpx.post(f"{self.settings.openai_base_url}/chat/completions", headers=headers, json=payload, timeout=60)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    async def _openai_stream(self, messages: list[AiMessage]):
        headers = {"Authorization": f"Bearer {self.settings.openai_api_key}"}
        payload = {
            "model": self.settings.openai_model,
            "messages": [m.model_dump() for m in messages],
            "temperature": self.settings.ai_temperature,
            "max_tokens": self.settings.ai_max_tokens,
            "stream": True,
        }
        async with httpx.AsyncClient(timeout=60) as client:
            async with client.stream("POST", f"{self.settings.openai_base_url}/chat/completions", headers=headers, json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    raw = line.removeprefix("data: ").strip()
                    if raw == "[DONE]":
                        break
                    data = json.loads(raw)
                    token = data["choices"][0].get("delta", {}).get("content", "")
                    if token:
                        yield token

    def _mock(self, messages: list[AiMessage]) -> str:
        last = next((m.content for m in reversed(messages) if m.role == "user"), "")
        system = " ".join(m.content for m in messages if m.role == "system")
        if "严格 JSON" in system:
            if has_high_risk_signal(last):
                return '{"signal":"HIGH_RISK","signalScore":4.0,"risk":"HIGH","confidence":0.95,"summary":"检测到明确交易欺诈或高风险付款信号"}'
            if has_consult_signal(last):
                return '{"signal":"SUSPECTED","signalScore":2.5,"risk":"MEDIUM","confidence":0.72,"summary":"检测到可疑交易信号"}'
            return '{"signal":"NORMAL","signalScore":0.0,"risk":"LOW","confidence":0.66,"summary":"未检测到明显交易风险信号"}'
        if "意图分类器" in system:
            if has_high_risk_signal(last):
                return "RISK"
            if has_consult_signal(last):
                return "CONSULT"
            return "CHAT"
        if "transaction_high_risk_interception" in system and has_high_risk_signal(last):
            return "这是典型的购物交易诈骗。请立即停止付款：不要再转账、不要透露验证码或支付密码、不要点击对方发来的链接或扫描二维码。马上在平台内发起订单申诉并举报该商家，保留聊天记录与支付凭证作为证据；如已付款，请第一时间联系支付渠道或银行申请止付。"
        if "当前由 ResponseAgent 以 support mode" in system:
            return "这条交易信息存在风险，请提高警惕：不要点击陌生链接、不要脱离平台私下转账，也不要透露验证码、银行卡号等敏感信息。建议保留聊天与订单凭证，通过官方渠道核实商家资质后再决定是否付款。"
        if "当前由 ResponseAgent 以 normal_chat mode" in system:
            return "我在。这个问题可以直接回答，请把具体情况发给我。"
        if "ContextAgent" in system and "SUFFICIENT" in system:
            return "SUFFICIENT"
        if "ContextAgent" in system:
            return last[:40] or "购物交易知识库"
        return "我在。商品、比价、下单、售后都可以问我；遇到可疑交易我也会帮你判断风险并给出处置建议。"


def format_history(history: list[AiMessage]) -> str:
    if not history:
        return "无"
    return "\n".join(f"{m.role}: {m.content}" for m in history[-20:])


HIGH_RISK_WORDS = ["私下转账", "绕过平台", "索要验证码", "索要支付密码", "钓鱼链接", "虚假客服", "冒充客服", "冒充官方", "盗刷", "账户被盗", "异常扣款", "解冻费", "保证金", "刷单返利", "刷信誉", "虚假退款", "诱导线下交易", "先转账", "先行垫付", "屏幕共享", "银行卡号", "身份证号"]
CONSULT_WORDS = ["返利", "返现", "超低价", "清仓", "中奖", "理赔", "加微信", "加QQ", "私下交易", "扫码", "点击链接", "陌生平台", "代购", "海外直邮", "免费领取", "提额"]


def has_high_risk_signal(text: str) -> bool:
    normalized = text.lower()
    return any(word in normalized for word in HIGH_RISK_WORDS)


def has_consult_signal(text: str) -> bool:
    normalized = text.lower()
    return any(word in normalized for word in CONSULT_WORDS)


def split_text(text: str, size: int) -> Iterable[str]:
    for index in range(0, len(text), size):
        yield text[index:index + size]
