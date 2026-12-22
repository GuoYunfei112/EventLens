"""Per-agent chat clients. Credentials live only in the current request."""

import http.client
import json
import os
import re
from dataclasses import dataclass, field
from ipaddress import ip_address
from urllib.parse import urlsplit

import requests

from . import model_providers


AGENTS = {"lead", "radar", "baseline", "did", "rdit", "placebo", "forecast"}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:+-]*(?:/[A-Za-z0-9][A-Za-z0-9_.:+-]*)*")


@dataclass(frozen=True, slots=True)
class _Provider:
    label: str
    models: tuple[str, ...]
    key_env: str
    endpoint: str


@dataclass(frozen=True, slots=True)
class Model:
    provider: str
    label: str
    model: str
    _key: str = field(repr=False)
    _endpoint: str = field(repr=False)
    _stored: bool = field(default=False, repr=False)


class ModelError(RuntimeError):
    """Only display-safe messages cross the client boundary."""

    @property
    def message(self):
        return str(self)


_PROVIDERS = {
    "qwen": _Provider(
        "通义千问 · 北京",
        ("qwen-plus", "qwen-flash"),
        "DASHSCOPE_API_KEY",
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
    ),
    "deepseek": _Provider(
        "DeepSeek",
        ("deepseek-flash", "deepseek-v4-pro"),
        "DEEPSEEK_API_KEY",
        "https://api.deepseek.com/chat/completions",
    ),
    "openai": _Provider(
        "OpenAI",
        ("gpt-4.1-mini", "gpt-4o-mini"),
        "OPENAI_API_KEY",
        "https://api.openai.com/v1/chat/completions",
    ),
    "siliconflow": _Provider(
        "硅基流动",
        ("Qwen/Qwen3.6-27B", "deepseek-ai/DeepSeek-V4-Flash"),
        "SILICONFLOW_API_KEY",
        "https://api.siliconflow.cn/v1/chat/completions",
    ),
    "moonshot": _Provider(
        "月之暗面 · Kimi",
        ("kimi-k3", "kimi-k3.1-pro"),
        "MOONSHOT_API_KEY",
        "https://api.moonshot.cn/v1/chat/completions",
    ),
}


def _catalog():
    """Only the server may configure an additional endpoint."""
    base = os.environ.get("EVENTLENS_BASE_URL", "").strip().rstrip("/")
    if not base or re.search(r"[\\?#\s\x00-\x1f\x7f]", base):
        return _PROVIDERS
    try:
        parsed = urlsplit(base)
        host = parsed.hostname
        if not host or parsed.username is not None or parsed.port == 0:
            return _PROVIDERS
        if parsed.scheme == "http":
            if host != "localhost" and not ip_address(host).is_loopback:
                return _PROVIDERS
        elif parsed.scheme != "https":
            return _PROVIDERS
    except ValueError:
        return _PROVIDERS
    custom = _Provider(
        "自定义 · OpenAI 兼容",
        ("local-model",),
        "EVENTLENS_API_KEY",
        base + "/chat/completions",
    )
    return {**_PROVIDERS, "custom": custom}


def providers() -> list[dict]:
    """Return public choices only, without environment names, URLs or tokens."""
    return [
        {
            "id": uid,
            "label": spec.label,
            "models": list(spec.models),
            "has_key": bool(os.environ.get(spec.key_env, "").strip()),
        }
        for uid, spec in _catalog().items()
    ]


def resolve(configs: dict) -> dict[str, Model]:
    """Resolve each explicitly configured agent. Omitted agents run locally."""
    if not isinstance(configs, dict) or not configs.keys() <= AGENTS:
        raise ValueError("请选择受支持的智能体。")
    catalog = _catalog()
    resolved = {}
    for agent, config in configs.items():
        if isinstance(config, dict) and set(config) == {"profile_id"}:
            # Resolve server-side. A caller cannot override transport or destination.
            from . import profiles

            profile = profiles.resolve(config)
            uid = profile["engine"]
            base = profile["base_url"]
            token = model_providers._credential(uid, profile["key"], base)
            resolved[agent] = Model(
                uid, profile["model_label"], profile["model"], token, base + "/chat/completions", True
            )
            continue
        if config == {"provider": "qoder"}:
            from . import engines

            if not engines.executable():
                raise ValueError("未检测到 Qoder CLI，请安装登录或改用本地规则。")
            resolved[agent] = Model("qoder", "Qoder CLI", "Qoder CLI", "", "")
            continue
        if (
            not isinstance(config, dict)
            or not config.keys() <= {"provider", "model", "key"}
            or not all(isinstance(v, str) for v in config.values())
        ):
            raise ValueError("模型配置格式有误，请重新选择服务商和模型。")
        uid = config.get("provider", "")
        if uid not in catalog:
            raise ValueError("该模型服务商不可用，请重新选择。")
        spec = catalog[uid]
        model = config.get("model", "").strip() or spec.models[0]
        if len(model) > 160 or not MODEL_ID.fullmatch(model):
            raise ValueError("模型名称格式有误，请检查模型编号。")
        key = config.get("key", "").strip() or os.environ.get(spec.key_env, "").strip()
        if not key:
            raise ValueError("缺少模型密钥，请填写密钥或使用本地分析。")
        if not re.fullmatch(r"[!-~]{1,4096}", key):
            raise ValueError("密钥格式有误，请检查空格或换行。")
        if model.startswith("sk-") or model == key:
            raise ValueError("请在模型名称栏填写模型编号。")
        if model_providers._includes_key(model):
            raise ValueError("请在模型名称栏填写模型编号。")
        resolved[agent] = Model(uid, spec.label, model, key, spec.endpoint)
    return resolved


def ask(model: Model, system: str, user: str, limit: int, *, turns=()) -> str:
    """Issue a single bounded request. Never propagate raw transport errors."""
    if not isinstance(model, Model) or type(limit) is not int or limit <= 0:
        raise ModelError("模型或输出长度设置有误。")
    if not isinstance(system, str) or not isinstance(user, str):
        raise ModelError("模型输入需要使用纯文本。")
    payload = {
        "model": model.model,
        "messages": [
            {"role": "system", "content": system},
            *turns,
            {"role": "user", "content": user},
        ],
        "stream": False,
    }
    contents = json.dumps(payload["messages"], ensure_ascii=False)
    if model_providers._includes_key(contents) or (model._key and model._key in contents):
        raise ModelError("输入可能包含密钥，已停止请求。请删除敏感信息后重试。")
    if model.provider == "qoder":
        from . import engines

        if not engines.BUDGET.acquire(blocking=False):
            raise ModelError("模型正在处理其他任务，请稍后重试。")
        try:
            prompt = json.dumps(payload["messages"][1:], ensure_ascii=False) if turns else user
            reply = engines._qoder(
                prompt, system=system, tokens=max(160, limit), timeout=24, phase="角色分析"
            )
            if not reply or model_providers._includes_key(reply):
                raise ModelError("CLI 未返回可用文字，请检查登录状态。")
            return reply
        except ValueError as exc:
            raise ModelError(str(exc)) from None
        finally:
            engines.BUDGET.release()
    if model.provider == "openai":
        payload["max_completion_tokens"] = limit
    else:
        payload["max_tokens"] = limit
    if model.provider in ("qwen", "siliconflow"):
        payload["enable_thinking"] = False
    elif model.provider == "deepseek":
        payload["thinking"] = {"type": "disabled"}
    elif model.provider == "moonshot" and model.model.startswith("kimi-k3"):
        payload["reasoning_effort"] = "low"
        # Reasoning may consume output tokens before the short answer.
        payload["max_tokens"] = 256 if limit <= 32 else 512

    try:
        # Keep the original server-admin-only endpoint for local models. New
        # profiles always use public HTTPS, with DNS pinned for the actual call.
        client = (
            requests if model.provider == "custom" and not model._stored else model_providers.transport
        )
        response = client.post(
            model._endpoint,
            headers={"Authorization": "Bearer " + model._key},
            json=payload,
            timeout=(3, 30 if limit > 400 else 12),
            allow_redirects=False,
        )
    except (requests.Timeout, TimeoutError):
        raise ModelError("模型响应超时，请稍后重试。") from None
    except (requests.RequestException, OSError, ValueError, http.client.HTTPException):
        raise ModelError("暂时无法连接模型服务，请检查网络。") from None

    status = response.status_code
    if status in (401, 403):
        raise ModelError("密钥无效或无访问权限，请核对服务商和密钥。")
    if status == 402:
        raise ModelError("模型服务余额不足。")
    if status == 429:
        raise ModelError("模型服务已限流或额度不足，请稍后重试。")
    if status in (400, 404, 422):
        raise ModelError("模型或请求参数不受支持，请核对模型名称。")
    if status != 200:
        raise ModelError("模型服务暂时不可用，请稍后重试。")
    try:
        choice = response.json()["choices"][0]
        text = choice["message"]["content"]
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        raise ModelError("模型返回格式异常，请稍后重试。") from None
    if choice.get("finish_reason") == "length":
        raise ModelError("模型回复被截断，请缩短问题或切换模型。")
    if not isinstance(text, str) or not text.strip():
        raise ModelError("模型未返回可用文字，请稍后重试。")
    if model._key in text or model._endpoint in text or model_providers._includes_key(text):
        raise ModelError("模型回复含敏感信息，已拦截。")
    if "\\u" in text:
        # A model can escape characters in JSON even when the wire text looks safe.
        try:
            decoded = json.dumps(
                json.loads(text[text.index("{") : text.rindex("}") + 1]), ensure_ascii=False
            )
        except (ValueError, RecursionError):
            raise ModelError("模型回复格式异常，请检查模型能力。") from None
        if model._key in decoded or model._endpoint in decoded or model_providers._includes_key(decoded):
            raise ModelError("模型回复含敏感信息，已拦截。")
    return text.strip()
