"""OpenAI-compatible JSON planners. Credentials are bound to a single endpoint."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import http.client
from ipaddress import ip_address
import json as jsonlib
import os
import re
import socket
import ssl
from time import monotonic
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    model: str
    env: str


CATALOG = {
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com", "deepseek-flash", "DEEPSEEK_API_KEY"),
    "qwen": Provider(
        "通义千问（阿里云百炼）",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "qwen-plus",
        "DASHSCOPE_API_KEY",
    ),
    "openai": Provider("OpenAI", "https://api.openai.com/v1", "gpt-4.1-mini", "OPENAI_API_KEY"),
    "siliconflow": Provider(
        "硅基流动", "https://api.siliconflow.cn/v1", "Qwen/Qwen3.6-27B", "SILICONFLOW_API_KEY"
    ),
    "moonshot": Provider("月之暗面 · Kimi", "https://api.moonshot.cn/v1", "kimi-k3", "MOONSHOT_API_KEY"),
    "custom": Provider("自定义 OpenAI 兼容接口", "", "", "EVENTLENS_CUSTOM_API_KEY"),
}
_QWEN_HOST = re.compile(
    r"(?:dashscope(?:-intl|-us)?|[a-z0-9][a-z0-9-]{0,62}\."
    r"(?:cn-beijing|ap-southeast-1|us-east-1|ap-northeast-1|cn-hongkong)\.maas)\.aliyuncs\.com"
)
_DNS = ThreadPoolExecutor(max_workers=3, thread_name_prefix="model-dns")
_BAD_URL = "请填写公网 HTTPS Base URL，不含账号密码、查询参数、片段或相对路径。"
_BAD_IP = "模型接口仅允许公网地址，请检查域名及其全部解析结果。"
_SECRET = re.compile(r"\bsk-[a-z0-9_-]{6,}|\bbearer\s+[\w.-]+", re.I)
_LIMIT = 1024 * 1024


def _provider(engine):
    if not isinstance(engine, str) or engine not in CATALOG:
        raise ValueError("请指定受支持的 API 服务商。")
    return CATALOG[engine]


def _includes_key(text):
    return bool(
        _SECRET.search(text)
        or any(
            len(token := os.getenv(name, "").strip()) >= 6 and token in text
            for name in ("EVENTLENS_API_KEY", *(p.env for p in CATALOG.values()))
        )
    )


def _public(ip):
    # Reject embedded/transition addresses as well as private, metadata and special-use networks.
    if (
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_link_local
        or ip.is_unspecified
        or ip.is_loopback
        or ip.is_private
        or str(ip) == "168.63.129.16"
        or ip.version == 6
        and (ip.ipv4_mapped or ip.sixtofour or ip.teredo)
    ):
        raise ValueError(_BAD_IP)


def _normalize_base(value):
    if (
        not isinstance(value, str)
        or not value.isascii()
        or len(value) > 384
        or not re.fullmatch(r"https://[a-zA-Z0-9._:\[\]-]+(?:/[a-zA-Z0-9._~/-]*)?", value)
        or _includes_key(value)
    ):
        raise ValueError(_BAD_URL)
    try:
        p = urlsplit(value)
        host, port = p.hostname, p.port
    except ValueError:
        raise ValueError(_BAD_URL) from None
    if (
        not host
        or len(host) > 253
        or port == 0
        or "//" in p.path
        or any(x in (".", "..") for x in p.path.split("/"))
    ):
        raise ValueError(_BAD_URL)
    display = f"[{host}]" if ":" in host else host
    if p.netloc.lower() != display + (f":{port}" if port is not None else ""):
        raise ValueError(_BAD_URL)
    try:
        ip = ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (
            len(labels) < 2
            or not re.fullmatch(r"[a-z][a-z0-9-]+", labels[-1])
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in labels)
            or labels[-1]
            in {
                "localhost",
                "local",
                "lan",
                "internal",
                "localdomain",
                "home",
                "onion",
                "arpa",
                "invalid",
            }
        ):
            raise ValueError(_BAD_IP) from None
    else:
        _public(ip)
    suffix = f":{port}" if port and port != 443 else ""
    path = p.path.rstrip("/").removesuffix("/chat/completions")
    if path.endswith("/chat/completions"):
        raise ValueError(_BAD_URL)
    return f"https://{display}{suffix}{path}"


def _base(engine, base_url):
    spec = _provider(engine)
    if not isinstance(base_url, str):
        raise ValueError(_BAD_URL)
    base = base_url.strip()
    if not base and engine in ("custom", "qwen"):
        base = os.getenv(f"EVENTLENS_{engine.upper()}_BASE_URL", "").strip()
    result = _normalize_base(base or spec.base_url)
    if engine == "deepseek" and result == spec.base_url + "/v1":
        return spec.base_url
    if engine == "qwen":
        parts = urlsplit(result)
        if not _QWEN_HOST.fullmatch(parts.netloc) or parts.path != "/compatible-mode/v1":
            raise ValueError("千问只接受阿里云百炼官方兼容地址，请核对所属地域和业务空间。")
    elif engine != "custom" and result != spec.base_url:
        raise ValueError(f"{spec.name} 预设仅允许该服务商的官方接口。")
    return result


def _default_model(engine):
    value = os.getenv(f"EVENTLENS_{engine.upper()}_MODEL", "").strip()
    if not value and (engine == os.getenv("EVENTLENS_ENGINE", "deepseek")):
        value = os.getenv("EVENTLENS_MODEL", "").strip()
    return value or CATALOG[engine].model


def _model(engine, model):
    if not isinstance(model, str):
        raise ValueError("模型名称应为文本。")
    selected = model.strip() or _default_model(engine)
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:@~+-]{0,159}", selected)
        or _includes_key(selected)
        or ".." in selected
        or "//" in selected
        or engine == "deepseek"
        and not re.fullmatch(r"deepseek-[a-zA-Z0-9._-]{1,60}", selected)
    ):
        raise ValueError(f"请检查 {CATALOG[engine].name} 的模型编号。")
    return selected


def validate_provider(engine, model="", base_url="", *, resolve=False):
    """Check static configuration. Every actual request additionally verifies and pins DNS."""
    base = _base(engine, base_url)
    chosen = _model(engine, model)
    if resolve:
        parts = urlsplit(base)
        _addresses(parts.hostname, parts.port or 443)
    return {"base_url": base, "model": chosen}


def _env_key(engine, base):
    try:
        bound = _base(engine, "")
    except ValueError:
        return ""
    if bound != base:
        return ""
    return os.getenv(CATALOG[engine].env, "").strip()


def providers():
    rows = []
    for engine, spec in CATALOG.items():
        try:
            base = _base(engine, "")
        except ValueError:
            base = spec.base_url
        try:
            model = _model(engine, "")
        except ValueError:
            model = spec.model
        rows.append(
            dict(
                id=engine,
                name=spec.name,
                base_url=base,
                model=model,
                env=spec.env,
                configured=bool(base and _env_key(engine, base)),
            )
        )
    return rows


def _addresses(host, port):
    future = _DNS.submit(socket.getaddrinfo, host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    try:
        records = future.result(timeout=4)
    except (OSError, TimeoutError, UnicodeError):
        future.cancel()
        raise ValueError("模型接口域名无法解析，请检查地址和网络。") from None
    result = []
    for family, _, _, _, sockaddr in records:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise ValueError(_BAD_IP)
        try:
            address = ip_address(sockaddr[0])
        except ValueError:
            raise ValueError(_BAD_IP) from None
        _public(address)
        result.append((family, (str(address), port)))
    if not result:
        raise ValueError(_BAD_IP)
    return list(dict.fromkeys(result))


@dataclass(frozen=True)
class _Reply:
    status_code: int
    body: bytes

    def json(self):
        return jsonlib.loads(self.body)


class PublicHTTPS:
    """Send exactly one POST. Resolve once, pin the numeric socket, retain host for TLS/SNI."""

    def post(self, url, *, json, headers, timeout, allow_redirects):
        if allow_redirects:
            raise ValueError("模型接口禁止重定向。")
        base = _normalize_base(url)
        if url != base + "/chat/completions":
            raise ValueError(_BAD_URL)
        p = urlsplit(url)
        host, port = p.hostname, p.port or 443
        addresses = _addresses(host, port)
        body = jsonlib.dumps(json, ensure_ascii=False, allow_nan=False).encode("utf-8")
        context = ssl.create_default_context()
        deadline = monotonic() + timeout[0]
        for family, destination in addresses:
            if monotonic() >= deadline:
                break
            try:
                with socket.socket(family, socket.SOCK_STREAM) as sock:
                    sock.settimeout(max(0.1, deadline - monotonic()))
                    sock.connect(destination)
                    tls = context.wrap_socket(sock, server_hostname=host)
            except OSError:
                continue
            # Do not follow redirects or reconnect by hostname. No proxy, netrc or cookies.
            with tls:
                conn = http.client.HTTPSConnection(host, port, context=context)
                conn.auto_open = False
                conn.sock = tls
                try:
                    tls.settimeout(timeout[1])
                    conn.request(
                        "POST",
                        p.path,
                        body=body,
                        headers={
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                            **headers,
                        },
                    )
                    with conn.getresponse() as r:
                        if r.status != 200:
                            return _Reply(r.status, b"")
                        content = bytearray()
                        stop = monotonic() + timeout[1]
                        while chunk := r.read1(65536):
                            if monotonic() >= stop or len(content) + len(chunk) > _LIMIT:
                                raise ValueError("模型响应超时或过大，已停止读取。")
                            content.extend(chunk)
                        return _Reply(r.status, bytes(content))
                finally:
                    conn.close()
        raise ValueError("无法安全连接模型接口，请核对网络或 HTTPS 证书。")


transport = PublicHTTPS()


def _credential(engine, key, base):
    spec = CATALOG[engine]
    if not isinstance(key, str):
        raise ValueError("请检查模型密钥。")
    bound = _env_key(engine, base)
    token = key.strip() or bound
    if not re.fullmatch(r"[!-~]{6,1024}", token):
        raise ValueError(f"未配置有效的 {spec.name} 密钥，请核对模型设置和对应地址。")
    if token != bound and any(
        token == os.getenv(name, "").strip()
        for name in ("EVENTLENS_API_KEY", *(p.env for p in CATALOG.values()))
    ):
        raise ValueError("该密钥已绑定其他模型接口，不能用于当前地址。")
    return token


def chat(engine, prompt, key, model, *, base_url="", system, tokens, timeout=40):
    config = validate_provider(engine, model, base_url)
    base, chosen = config["base_url"], config["model"]
    token = _credential(engine, key, base)
    if any(token in value for value in (prompt, system, chosen, base)) or _includes_key(prompt):
        raise ValueError("待发送的内容可能包含密钥，已停止请求。")
    payload = dict(
        model=chosen,
        stream=False,
        messages=[dict(role="system", content=system), dict(role="user", content=prompt)],
    )
    if engine == "openai":
        payload["max_completion_tokens"] = tokens
    else:
        payload["max_tokens"] = tokens
    if engine not in ("custom", "moonshot", "siliconflow"):
        payload["response_format"] = {"type": "json_object"}
    if engine == "deepseek":
        payload.update(thinking={"type": "disabled"}, temperature=0)
    elif engine in ("qwen", "siliconflow"):
        payload["enable_thinking"] = False
    elif engine == "moonshot" and chosen.startswith("kimi-k3"):
        payload["reasoning_effort"] = "low"
    label = CATALOG[engine].name
    try:
        response = transport.post(
            base + "/chat/completions",
            json=payload,
            headers={"Authorization": "Bearer " + token},
            timeout=(5, min(40, max(1, timeout))),
            allow_redirects=False,
        )
    except ValueError as exc:
        if str(exc) in (_BAD_IP, _BAD_URL):
            raise ValueError(str(exc)) from None
        raise ValueError(f"{label} 安全连接或响应校验失败，请检查接口地址和网络。") from None
    except TimeoutError:
        raise ValueError(f"{label} 接口响应超时，请稍后重试或调整模型超时上限。") from None
    except (OSError, http.client.HTTPException, UnicodeError):
        raise ValueError(f"{label} 接口暂时无法访问，请检查网络和接口地址。") from None
    if response.status_code != 200:
        code = response.status_code
        message = {
            400: "模型或参数无效，请核对模型 ID 和兼容接口",
            401: "密钥无效或地域不匹配，请核对密钥所属的服务商和区域",
            402: "余额不足，请检查服务商账户",
            403: "没有调用权限，请检查模型授权",
            404: "未找到模型或接口地址，请核对模型 ID 和 Base URL",
            408: "请求超时，请稍后重试",
            422: "参数或模型能力不匹配，请换用支持 JSON 的对话模型",
            429: "额度不足或请求限流，请检查配额或稍后重试",
        }.get(code, "已拒绝重定向，请填写最终接口地址" if 300 <= code < 400 else "服务不可用，请稍后重试")
        raise ValueError(f"{label} API {message}。")
    try:
        choice = response.json()["choices"][0]
        text = choice["message"]["content"]
        if (
            not isinstance(text, str)
            or not text.strip()
            or token in text
            or _includes_key(text)
            or choice.get("finish_reason") not in (None, "stop")
        ):
            raise ValueError()
        if "\\u" in text:
            decoded = jsonlib.loads(text[text.index("{") : text.rindex("}") + 1])
            normalized = jsonlib.dumps(decoded, ensure_ascii=False)
            if token in normalized or _includes_key(normalized):
                raise ValueError()
        return text
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError):
        raise ValueError(f"{label} 返回内容不完整或未通过安全检查，请核对模型或切换兼容接口。") from None


def check_connection(engine, key, model, base_url=""):
    config = validate_provider(engine, model, base_url)
    text = chat(
        engine,
        '请只回复 {"ok":true}',
        key,
        config["model"],
        base_url=config["base_url"],
        system="仅测试 JSON 输出能力。请按指定结构返回一个 JSON 对象。",
        tokens=160,
    )
    try:
        parsed = jsonlib.loads(text[text.index("{") : text.rindex("}") + 1])
        if not isinstance(parsed, dict) or parsed.get("ok") is not True:
            raise ValueError()
    except (ValueError, RecursionError):
        raise ValueError("已收到模型回复，但未通过 JSON 格式测试，请确认模型支持指令输出。") from None
    return dict(ok=True, engine=engine, model=config["model"], message="已连接，模型通过 JSON 回复测试。")
