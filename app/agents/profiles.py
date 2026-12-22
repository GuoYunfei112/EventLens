"""Local model profiles. API keys never appear in profile listings or research history."""

from __future__ import annotations

import base64
import ctypes
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
from threading import RLock

from flask import jsonify, request

from . import engines, model_providers


FILE = Path(__file__).resolve().parents[1] / ".local" / "model-profiles.json"
_LOCK = RLock()
_SESSION = {}
_CHECKS = {}
_SALT = secrets.token_bytes(32)
_ID = re.compile(r"[0-9a-f]{32}")
_BAD = re.compile(r"(?i)sk-[\w.-]{6,}|\bbearer\s+|\b(?:key|token|secret|password)\s*[:=]|[\x00-\x1f\x7f]")
_PUBLIC = ("id", "name", "engine", "model", "base_url", "auth")
_CAN_SEAL = os.name == "nt"
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _test_id(p, key):
    """Remember probes only for this service and exactly these credentials."""
    if p["engine"] == "qoder":
        identity = ["qoder", engines.executable()]
    else:
        effective = key or model_providers._env_key(p["engine"], p["base_url"])
        identity = [p["engine"], p["model"], p["base_url"], effective]
    return hmac.digest(_SALT, json.dumps(identity).encode(), "sha256")


def _record(identifier, ok, message):
    with _LOCK:
        if len(_CHECKS) >= 80:
            _CHECKS.pop(next(iter(_CHECKS)))
        _CHECKS[identifier] = dict(
            ok=ok, message=message, checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds")
        )


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _bind(p):
    return hashlib.sha256(json.dumps([p["id"], p["engine"], p["base_url"]]).encode()).digest()


def _crypt(payload: bytes, p: dict, *, decrypt=False):
    """DPAPI user scope, UI forbidden. Bind each secret to this profile's destination."""
    if not _CAN_SEAL:
        raise ValueError("当前系统不支持 Windows 用户加密，请选择仅本次服务使用。")
    from ctypes import wintypes

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    ptr = ctypes.POINTER(_Blob)
    fn.argtypes = [ptr, ctypes.c_void_p, ptr, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ptr]
    fn.restype = wintypes.BOOL
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p

    def blob(data):
        return _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data), ctypes.c_void_p))

    result = _Blob()
    if not fn(
        ctypes.byref(blob(payload)),
        None,
        ctypes.byref(blob(_bind(p))),
        None,
        None,
        1,
        ctypes.byref(result),
    ):
        raise ValueError("Windows 加密凭据不可用，请重新填写密钥或选择仅本次服务使用。")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(result.data, 0, result.size)
        kernel.LocalFree(result.data)


def _read():
    try:
        rows = json.loads(FILE.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or any(
            not isinstance(v, dict)
            or any(not isinstance(v.get(k), str) for k in _PUBLIC)
            or not _ID.fullmatch(v["id"])
            or v["auth"] not in ("local", "session", "environment")
            for v in rows
        ):
            raise ValueError()
        return {v["id"]: v for v in rows}
    except FileNotFoundError:
        return {}
    except (ValueError, OSError, RecursionError):
        raise ValueError("本地模型配置文件无法读取，已保留原文件。") from None


def _write(rows):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=FILE.parent, encoding="utf-8", delete=False) as fh:
        path = Path(fh.name)
        try:
            json.dump(list(rows.values()), fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
            fh.close()
            os.replace(path, FILE)
        finally:
            fh.close()
            path.unlink(missing_ok=True)


def _catalog():
    return {p["id"]: p for p in engines.providers()}


def _env_ok(row):
    provider = _catalog().get(row["engine"])
    return bool(
        provider
        and provider["configured"]
        and provider["base_url"].rstrip("/") == row["base_url"].rstrip("/")
    )


def _secret(row):
    if row["auth"] == "environment":
        if _env_ok(row):
            return ""
        raise ValueError("未检测到与这个接口匹配的环境密钥，请在模型设置中填写。")
    if row["auth"] == "session":
        key = _SESSION.get(_bind(row))
        if key:
            return key
        raise ValueError("本次服务未保留密钥，请编辑该模型并重新填写。")
    try:
        return _crypt(base64.b64decode(row["sealed"], validate=True), row, decrypt=True).decode("ascii")
    except (ValueError, TypeError, KeyError, OSError):
        raise ValueError("无法解密已保存的密钥，请用当前 Windows 账户重新填写。") from None


def _public(row):
    try:
        key = _secret(row)
        verification = _CHECKS.get(_test_id(row, key))
        ready = True
    except ValueError:
        ready = False
        verification = None
    return {k: row[k] for k in _PUBLIC} | dict(configured=ready, verification=verification)


def listing():
    with _LOCK:
        return dict(
            providers=engines.providers(),
            profiles=[_public(v) for v in _read().values()],
            encryption=_CAN_SEAL,
            qoder=dict(
                configured=bool(engines.executable()),
                verification=_CHECKS.get(_test_id({"engine": "qoder"}, "")),
            ),
        )


def _find(rows, identifier):
    if not isinstance(identifier, str) or not _ID.fullmatch(identifier) or identifier not in rows:
        raise ValueError("未找到该模型，请刷新页面后重新选择。")
    return rows[identifier]


def _prepare(body, rows):
    if not all(isinstance(body.get(k, ""), str) for k in (*_PUBLIC, "key")):
        raise ValueError("请检查模型配置字段。")
    old = _find(rows, body["id"]) if body.get("id") else None
    engine = body.get("engine", "")
    if engine not in _catalog():
        raise ValueError("请选择模型提供商。")
    spec = engines.validate_provider(
        engine, body.get("model", "").strip(), body.get("base_url", "").strip()
    )
    name = body.get("name", "").strip() or spec["model"]
    if (
        len(name) > 72
        or _BAD.search(name)
        or _BAD.search(spec["model"])
        or model_providers._includes_key(name)
    ):
        raise ValueError("请检查模型名称，勿在名称中填写密钥。")
    p = dict(id=old["id"] if old else secrets.token_hex(16), name=name, engine=engine, **spec)
    auth = body.get("auth") or (old["auth"] if old else "session")
    if auth not in ("session", "local", "environment"):
        raise ValueError("请选择密钥保存方式。")
    p["auth"] = auth
    key = body.get("key", "").strip()
    if auth == "environment":
        if key or not _env_ok(p):
            raise ValueError("未检测到与接口匹配的环境密钥，请手动填写。")
    else:
        if not key and old and old["auth"] != "environment":
            if _bind(old) != _bind(p):
                raise ValueError("切换提供商或修改接口地址后，请重新填写密钥。")
            key = _secret(old)
        if not re.fullmatch(r"[!-~]{6,1024}", key):
            raise ValueError("请填写有效的 API 密钥，不能包含空格或换行。")
        if any(key in x for x in (name, p["model"], p["base_url"])):
            raise ValueError("请只在 API 密钥栏填写密钥。")
    model_providers._credential(engine, key, spec["base_url"])
    return p, key


def save(body):
    with _LOCK:
        rows = _read()
        p, key = _prepare(body, rows)
        if any(
            x["id"] != p["id"] and x["name"].casefold() == p["name"].casefold() for x in rows.values()
        ):
            raise ValueError("该名称已经使用，请更换显示名称。")
        old = rows.get(p["id"])
        if p["auth"] == "local":
            p["sealed"] = base64.b64encode(_crypt(key.encode("ascii"), p)).decode("ascii")
        rows[p["id"]] = p
        _write(rows)
        if old:
            _SESSION.pop(_bind(old), None)
        if p["auth"] == "session":
            _SESSION[_bind(p)] = key
        return dict(profile=_public(p))


def remove(identifier):
    with _LOCK:
        rows = _read()
        old = _find(rows, identifier)
        del rows[identifier]
        _write(rows)
        _SESSION.pop(_bind(old), None)
        return dict(ok=True)


def _probe_cli():
    if not engines.BUDGET.acquire(blocking=False):
        raise ValueError("模型正在处理其他任务，请稍后重试。")
    try:
        text = engines._qoder(
            '只输出 {"ok":true}',
            system="连接测试。只返回指定 JSON 对象。",
            tokens=160,
            timeout=30,
            phase="连接测试",
        )
        try:
            data = json.loads(text[text.index("{") : text.rindex("}") + 1])
            if not isinstance(data, dict) or data.get("ok") is not True:
                raise ValueError()
        except (ValueError, RecursionError):
            raise ValueError("Qoder 未通过 JSON 回复测试，请检查登录状态或切换模型。") from None
    finally:
        engines.BUDGET.release()


def test(body):
    is_cli = body == {"engine": "qoder"}
    with _LOCK:
        p, key = (body, "") if is_cli else _prepare(body, _read())
        identifier = _test_id(p, key)
    try:
        if is_cli:
            _probe_cli()
        else:
            engines.check_connection(p["engine"], key, p["model"], p["base_url"])
    except ValueError as exc:
        # Only display-safe errors from the provider adapters reach this layer.
        message = str(exc)
        if (key and key in message) or model_providers._includes_key(message):
            message = "测试未通过，请核对模型、地址和凭据。"
        _record(identifier, False, message)
        raise ValueError(message) from None
    message = "连接成功，模型通过 JSON 回复测试。"
    _record(identifier, True, message)
    return dict(ok=True, message=message)


def resolve(body):
    """Never combine a browser-supplied routing field with a stored credential."""
    result = dict(body)
    result.pop("model_label", None)
    if "profile_id" not in result:
        return result
    with _LOCK:
        p = _find(_read(), result.pop("profile_id"))
        spec = engines.validate_provider(p["engine"], p["model"], p["base_url"])
        result.update(engine=p["engine"], model_label=p["name"], key=_secret(p), **spec)
    return result


def register(server, local_sender):
    @server.route("/api/agent/models", methods=["GET", "POST"])
    @server.route("/api/agent/models/test", methods=["POST"])
    @server.route("/api/agent/models/<identifier>", methods=["DELETE"])
    def agent_profiles(identifier=None):
        if not local_sender():
            return jsonify(error="请从本机打开研究页面。"), 403, _HEADERS
        try:
            if request.method in ("GET", "HEAD"):
                data = listing()
            elif request.method == "DELETE":
                data = remove(identifier)
            else:
                if not request.content_length or request.content_length > 16384:
                    return jsonify(error="请检查模型设置的长度。"), 413, _HEADERS
                body = request.get_json(silent=True)
                if not isinstance(body, dict):
                    raise ValueError("请检查模型设置的内容。")
                data = test(body) if request.path.endswith("/test") else save(body)
            return jsonify(data), 200, _HEADERS
        except ValueError as exc:
            return jsonify(error=str(exc)), 400, _HEADERS
        except Exception:
            return jsonify(error="模型设置暂时不可用，请检查本机目录及权限。"), 500, _HEADERS
