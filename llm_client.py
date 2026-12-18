"""One tiny client for both brains.

DeepSeek is the default thinking model.  DashScope (Qwen) is kept as a
fallback so the app still works with a single key, and so Live Words / writing
assist never go dark just because one provider is missing.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DASHSCOPE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

_KEY_RE = re.compile(r"sk-[A-Za-z0-9._\-]+")


def _key(name):
    """Read a key from the environment and clean what people paste in.

    Real-world copy/paste produces things like ``Deepseek api：sk-abc`` or a
    trailing newline.  A single non-ASCII character there makes urllib raise
    ``UnicodeEncodeError('latin-1', ...)`` and the whole app looks dead.
    """
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return ""
    match = _KEY_RE.search(raw)
    if match:
        return match.group(0)
    return re.sub(r"\s+", "", raw)


def provider(prefer=""):
    """Return 'deepseek', 'dashscope' or '' (nothing configured)."""
    order = (prefer or os.getenv("LLM_PREFER") or "").lower()
    has_deep = bool(_key("DEEPSEEK_API_KEY"))
    has_dash = bool(_key("DASHSCOPE_API_KEY"))
    if order == "dashscope":
        return "dashscope" if has_dash else ("deepseek" if has_deep else "")
    if order == "deepseek":
        return "deepseek" if has_deep else ("dashscope" if has_dash else "")
    return "deepseek" if has_deep else ("dashscope" if has_dash else "")


def available():
    return bool(_key("DEEPSEEK_API_KEY") or _key("DASHSCOPE_API_KEY"))


def _endpoint(which):
    if which == "deepseek":
        base = (os.getenv("DEEPSEEK_BASE_URL") or "").strip()
        return base or DEEPSEEK_URL
    base = (os.getenv("DASHSCOPE_BASE_URL") or "").strip()
    return base or DASHSCOPE_URL


def _model(which, model=""):
    model = (model or "").strip()
    if model:
        return model
    if which == "deepseek":
        return (os.getenv("DEEPSEEK_MODEL") or "deepseek-chat").strip() or "deepseek-chat"
    return (os.getenv("QWEN_TEXT_MODEL") or "qwen-plus").strip() or "qwen-plus"


def _max_tokens(value=None):
    if value:
        try:
            return max(32, min(4000, int(value)))
        except (TypeError, ValueError):
            pass
    try:
        return max(32, min(4000, int(os.getenv("LLM_MAX_TOKENS") or 320)))
    except ValueError:
        return 320


def _post(which, payload, timeout=60, stream=False):
    url = _endpoint(which)
    env_name = "DEEPSEEK_API_KEY" if which == "deepseek" else "DASHSCOPE_API_KEY"
    key = _key(env_name)
    if not key:
        raise RuntimeError("No API key configured")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
        "Authorization": "Bearer " + key,
    }
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as ex:
        detail = ""
        try:
            detail = ex.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        raise RuntimeError("LLM HTTP %s %s" % (ex.code, detail)) from None
    except urllib.error.URLError as ex:
        raise RuntimeError("LLM network error: %s" % ex.reason) from None


def _content(message):
    content = (message or {}).get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts).strip()
    return ""


def _with_retry(fn, attempts=2):
    last = None
    for index in range(attempts):
        try:
            return fn()
        except Exception as ex:
            last = ex
            # 401/400 are not worth retrying
            if "HTTP 4" in str(ex):
                raise
            if index + 1 < attempts:
                time.sleep(0.8)
    raise last


def chat(messages, model="", temperature=0.7, max_tokens=None, json_mode=False,
         timeout=60, prefer=""):
    which = provider(prefer)
    if not which:
        raise RuntimeError("No API key configured")
    payload = {
        "model": _model(which, model),
        "messages": messages,
        "max_tokens": _max_tokens(max_tokens),
    }
    name = payload["model"]
    if not name.startswith("deepseek-reasoner"):
        payload["temperature"] = temperature
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    def run():
        with _post(which, payload, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
        return _content((data.get("choices") or [{}])[0].get("message"))

    return _with_retry(run)


def chat_stream(messages, model="", temperature=0.7, max_tokens=None, timeout=90,
                prefer=""):
    """Yield text deltas as they arrive.  SSE keeps replies feeling alive."""
    which = provider(prefer)
    if not which:
        raise RuntimeError("No API key configured")
    payload = {
        "model": _model(which, model),
        "messages": messages,
        "max_tokens": _max_tokens(max_tokens),
        "stream": True,
    }
    if not payload["model"].startswith("deepseek-reasoner"):
        payload["temperature"] = temperature

    def stream():
        response = _post(which, payload, timeout=timeout, stream=True)
        with response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if not chunk or chunk == "[DONE]":
                    if chunk == "[DONE]":
                        break
                    continue
                try:
                    event = json.loads(chunk)
                except json.JSONDecodeError:
                    continue
                choices = event.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = delta.get("content")
                if piece is None:
                    piece = delta.get("text")
                if isinstance(piece, str) and piece:
                    yield piece

    got = False
    for piece in stream():
        got = True
        yield piece
    if not got:
        # Some gateways ignore stream=True; fall back to a normal call.
        text = chat(messages, model=model, temperature=temperature,
                    max_tokens=max_tokens, timeout=timeout, prefer=which)
        if text:
            yield text


def json_chat(messages, model="", max_tokens=300, timeout=60, prefer=""):
    raw = chat(messages, model=model, max_tokens=max_tokens, json_mode=True,
               timeout=timeout, prefer=prefer)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.I).strip()
    if not text:
        return None
    start = text.find("[")
    brace = text.find("{")
    if start >= 0 and (brace < 0 or start < brace):
        end = text.rfind("]")
        if end > start:
            text = text[start:end + 1]
    elif brace >= 0:
        end = text.rfind("}")
        if end > brace:
            text = text[brace:end + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None