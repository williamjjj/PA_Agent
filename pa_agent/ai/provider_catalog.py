"""Documented provider presets and request capabilities, verified 2026-12-08.

The UI and client use the same capability table. Unknown model routes send no
invented reasoning or speed parameters. Context is a local input budget.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

OPENAI_CURRENT_MODELS = ("gpt-6.2-sol", "gpt-6.2-astra")


@dataclass(frozen=True)
class ProviderPreset:
    id: str
    label: str
    base_url: str
    model: str
    documentation: str
    input_budget: int = 128_000


PRESETS = (
    ProviderPreset("openai", "OpenAI", "https://api.openai.com/v1", "gpt-6.2-sol",
                   "https://developers.openai.com/api/docs/guides/latest-model", 900_000),
    ProviderPreset("google", "Google / Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/",
                   "gemini-4-hydrogen", "https://ai.google.dev/gemini-api/docs/openai", 900_000),
    ProviderPreset("deepseek", "DeepSeek", "https://api.deepseek.com", "deepseek-flash",
                   "https://api-docs.deepseek.com/guides/thinking_mode/", 900_000),
    ProviderPreset("glm", "GLM / 智谱", "https://open.bigmodel.cn/api/paas/v4/", "glm-5.2",
                   "https://docs.bigmodel.cn/cn/guide/models/text/glm-5.2", 900_000),
    ProviderPreset("minimax", "MiniMax", "https://api.minimax.io/v1", "MiniMax-M4",
                   "https://platform.minimax.io/docs/api-reference/text-openai-api", 900_000),
    ProviderPreset("qwen", "Qwen / 阿里云百炼", "https://dashscope.aliyuncs.com/compatible-mode/v1",
                   "qwen-plus", "https://www.alibabacloud.com/help/en/model-studio/deep-thinking", 900_000),
    ProviderPreset("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "openai/gpt-5.4",
                   "https://openrouter.ai/docs/guides/best-practices/reasoning-tokens", 900_000),
    ProviderPreset("custom", "自定义 API（OpenAI 兼容）", "", "", ""),
)
PRESET_BY_ID = {preset.id: preset for preset in PRESETS}


def model_context_limit(provider: str, model: str) -> int | None:
    """Only report capacities verified for the specific model family."""
    model = model.lower()
    if provider == "openai" and model in (*OPENAI_CURRENT_MODELS, "gpt-5.4"):
        return 1_050_000
    if provider == "deepseek" and model in {"deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash"}:
        return 1_000_000
    if provider == "glm" and model == "glm-5.2":
        return 1_048_576
    if provider == "glm" and model.startswith("glm-4.7"):
        return 200_000
    if provider == "minimax" and model in {"minimax-m4", "minimax-m3.1-flash", "minimax-m3"}:
        return 1_000_000
    if provider == "google" and model == "gemini-4-hydrogen":
        return 1_048_576
    if provider == "qwen" and model in {"qwen-plus", "qwen-flash", "qwen4-max", "qwen3.7-plus", "qwen3.8-flash"}:
        return 1_000_000
    if provider == "openrouter" and model == "openai/gpt-5.4":
        return 1_050_000
    return None


def model_input_limit(provider: str, model: str) -> int | None:
    """A separate input ceiling where the official model page specifies one."""
    if provider == "openai" and model.lower() in OPENAI_CURRENT_MODELS:
        return 922_000
    return None


def infer_provider(base_url: str) -> str:
    host = (urlparse(base_url).hostname or "").lower()
    domains = {
        "api.openai.com": "openai", "generativelanguage.googleapis.com": "google",
        "api.deepseek.com": "deepseek", "open.bigmodel.cn": "glm",
        "api.z.ai": "glm", "api.minimax.io": "minimax", "api.minimax.chat": "minimax",
        "api.minimaxi.com": "minimax", "dashscope.aliyuncs.com": "qwen",
        "dashscope-intl.aliyuncs.com": "qwen", "dashscope-us.aliyuncs.com": "qwen",
        "openrouter.ai": "openrouter",
    }
    if host.endswith(".maas.aliyuncs.com"):
        return "qwen"
    return domains.get(host, "custom")


def provider_id(settings: Any) -> str:
    configured = getattr(settings, "provider_id", "auto")
    if configured == "auto":
        return infer_provider(settings.base_url)
    return configured


@dataclass(frozen=True)
class Capabilities:
    efforts: tuple[str, ...] = ()
    toggle: bool = False
    always_thinking: bool = False
    speed: bool = False
    note: str = "此模型未配置可核验的推理参数，使用服务默认值。"
    api_speeds: tuple[str, ...] = ("follow", "standard", "priority", "flex")


def capabilities(provider: str, model: str) -> Capabilities:
    model = model.lower()
    if provider == "deepseek" and model.startswith("deepseek-"):
        return Capabilities(("low", "high", "max"), True, note="DeepSeek 支持思考开关及 low / high / max；速度由服务调度。")
    if provider == "openai":
        if model in OPENAI_CURRENT_MODELS:
            return Capabilities(
                ("low", "medium", "high", "xhigh", "max"), False, True, True,
                "GPT-6.2 始终思考；支持标准与 Fast，不支持 Flex。可填写 gpt-6.2-sol 或 gpt-6.2-astra。",
                api_speeds=("follow", "standard", "priority"),
            )
        if model.startswith(("gpt-5.4", "gpt-5.2")) and "pro" not in model:
            return Capabilities(("low", "medium", "high", "xhigh"), True, speed=True,
                                note="思考关闭使用 none；速度对应服务档位，实际可用性取决于模型与账户。")
        if model.startswith("gpt-5.1"):
            return Capabilities(("low", "medium", "high"), True, speed=True,
                                note="思考关闭使用 none；服务档位由 OpenAI 账户决定。")
        if model in {"gpt-5", "gpt-5-mini", "gpt-5-nano"}:
            return Capabilities(("minimal", "low", "medium", "high"), False, True, True,
                                "此型号通过 minimal 降低思考量，未提供关闭档位。")
        if model.startswith(("o3", "o4-mini")) and "pro" not in model:
            return Capabilities(("low", "medium", "high"), False, True, True,
                                "此推理型号始终思考；服务档位以账户可用性为准。")
        return Capabilities(note="该型号的推理与速度能力未登记，使用 OpenAI 默认设置。")
    if provider == "google":
        if model.startswith("gemini-4"):
            efforts = ("low", "medium", "high", "xhigh") if model in {"gemini-4-hydrogen", "gemini-4-neon"} else ("low", "medium", "high")
            return Capabilities(efforts, False, True, True, note="Gemini 4 始终思考；推理映射至 thinking_level，速度使用 service_tier。")
        if model.startswith("gemini-3"):
            efforts = ("minimal", "low", "medium", "high") if "flash" in model else ("low", "high")
            return Capabilities(efforts, False, True, note="Gemini 3 始终思考；各型号支持的思考档位不同。")
        if model.startswith("gemini-2.5"):
            return Capabilities(("low", "medium", "high"), "pro" not in model, "pro" in model,
                                note="档位映射至 Gemini 的 thinking_budget；Pro 保留思考。")
    if provider == "glm":
        if model.startswith("glm-5.2"):
            return Capabilities(("high", "max"), True, note="GLM-5.2 使用 thinking 开关与 high / max 推理档位。")
        if model.startswith(("glm-5.3", "glm-5.4")):
            return Capabilities((), False, True, note="此 GLM 型号强制思考；推理深度使用服务默认值。")
        if model.startswith(("glm-4.5", "glm-4.6", "glm-4.7", "glm-5")):
            return Capabilities((), True, note="该 GLM 型号支持思考开关；推理深度使用服务默认值。")
    if provider == "minimax":
        if model in {"minimax-m4", "minimax-m3.1-flash"}:
            return Capabilities(("low", "medium", "high", "xhigh", "max"), False, True,
                                note="此 MiniMax 型号始终思考；独立服务速度档位未开放。")
        if model == "minimax-m3":
            return Capabilities((), True, note="MiniMax-M3 支持思考开关，不支持推理深度调整。")
        return Capabilities((), False, True, note="MiniMax 旧型号使用默认思考策略，无可调推理档位。")
    if provider == "qwen" and model.startswith(("qwen-plus", "qwen-flash", "qwen3", "qwen4")):
        only = "thinking" in model
        return Capabilities((), not only, only, note="百炼使用 enable_thinking；此预设不把思考 token 预算伪装成通用 effort 档位。")
    if provider == "openrouter":
        return Capabilities(("minimal", "low", "medium", "high", "xhigh", "max"), True,
                            note="OpenRouter 统一 reasoning 接口会映射到目标模型；模型需支持 reasoning，独立速度使用路由默认值。")
    return Capabilities()


def reasoning_parameters(settings: Any, thinking: bool | None, effort: str | None) -> tuple[dict, str | None] | None:
    """Return supported extras/effort; None allows existing legacy auto routes."""
    provider = provider_id(settings)
    if provider == "custom" and getattr(settings, "provider_id", "auto") == "auto":
        return None
    cap = capabilities(provider, settings.model)
    enabled = settings.thinking if thinking is None else thinking
    enabled = enabled or cap.always_thinking
    requested = effort or settings.reasoning_effort
    selected = requested if requested in cap.efforts else (cap.efforts[0] if cap.efforts else None)
    if provider in {"deepseek", "glm"} and (cap.toggle or cap.always_thinking):
        return {"thinking": {"type": "enabled" if enabled else "disabled"}}, selected if enabled else None
    if provider in {"openai", "google"} and cap.efforts:
        return {}, selected if enabled else "none"
    if provider == "minimax":
        extra = {"reasoning_split": True}
        if cap.toggle:
            extra["thinking"] = {"type": "adaptive" if enabled else "disabled"}
        return extra, selected if enabled else None
    if provider == "qwen" and (cap.toggle or cap.always_thinking):
        return ({"enable_thinking": enabled} if cap.toggle else {}), None
    if provider == "openrouter":
        return {"reasoning": {"effort": selected} if enabled else {"enabled": False}}, None
    return {}, None


def apply_request_options(settings: Any, options: dict[str, Any]) -> None:
    """Use standard completion limits and speed fields only where supported."""
    provider = provider_id(settings)
    if provider in {"openai", "google", "glm", "minimax", "qwen", "openrouter"} or getattr(settings, "provider_id", "auto") == "custom":
        # Provider defaults are model specific. An arbitrary 384K output cap
        # fails on many models, so let these services choose their own limit.
        options.pop("max_tokens", None)
        options.pop("temperature", None)
    cap = capabilities(provider, settings.model)
    if provider == "openai" and settings.model.lower() in OPENAI_CURRENT_MODELS:
        for unsupported in ("top_p", "logprobs", "top_logprobs"):
            options.pop(unsupported, None)
    if provider in {"openai", "google"} and cap.speed:
        speed = getattr(settings, "api_speed", "follow")
        if speed not in cap.api_speeds:
            raise ValueError("当前模型不支持所选速度档位，请在 AI 设置中选择服务默认、标准或 Fast。")
        if speed != "follow":
            standard = "standard" if provider == "google" else "default"
            fast = "fast" if provider == "openai" and settings.model.lower() in OPENAI_CURRENT_MODELS else "priority"
            options["service_tier"] = {"standard": standard, "priority": fast, "flex": "flex"}[speed]


def check_input_budget(settings: Any, messages: list[dict]) -> None:
    from pa_agent.ai.token_counter import estimate_tokens
    budget = int(settings.context_window)
    used = estimate_tokens(messages)
    if budget > 0 and used > budget:
        raise ValueError(f"输入约 {used:,} token，超过设置的本地输入预算 {budget:,}。请减少分析 K 线或对话长度，或按模型实际容量调整预算。")
    input_limit = model_input_limit(provider_id(settings), settings.model) if settings.backend == "api" else None
    if input_limit and used > input_limit:
        raise ValueError(f"输入约 {used:,} token，超过所选模型官方输入上限 {input_limit:,}。请减少分析 K 线或对话长度。")
    limit = model_context_limit(provider_id(settings), settings.model) if settings.backend == "api" else None
    if limit and used >= limit:
        raise ValueError(f"输入约 {used:,} token，已达到所选模型官方总上下文上限 {limit:,}，且还需为输出留出余量。请减少分析 K 线或对话长度。")
