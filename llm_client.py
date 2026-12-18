"""One tiny client for the thinking model.

Every backend this app talks to — DashScope's compatible mode, a local Ollama,
any OpenAI-shaped gateway — speaks the same chat-completions dialect, so there
is exactly one transport here.  Where it points is decided by the environment:

    LLM_BASE_URL   full endpoint, e.g. http://127.0.0.1:11434/v1/chat/completions
    LLM_API_KEY    bearer token (Ollama ignores it, but something must be there)
    LLM_MODEL      model name, e.g. qwen2.5:7b-instruct

Unset, those fall back to DashScope + the saved DashScope key, so a single key
is still enough to run the app.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request

DASHSCOPE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

_KEY_RE = re.compile(r"sk-[A-Za-z0-9._\-]+")


def _key(name):
    """Read a key from the environment and clean what people paste in.

    Real-world copy/paste arrives with things like ``api：sk-abc`` or a trailing
    newline.  A single non-ASCII character there makes urllib raise
    ``UnicodeEncodeError('latin-1', ...)`` and the whole app looks dead.
    """
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return ""
    match = _KEY_RE.search(raw)
    if match:
        return match.group(0)
    return re.sub(r"\s+", "", raw)


def _endpoint():
    base = (os.getenv("LLM_BASE_URL") or os.getenv("DASHSCOPE_BASE_URL") or "").strip()
    return base or DASHSCOPE_URL


def _api_key():
    return _key("LLM_API_KEY") or _key("DASHSCOPE_API_KEY")


def provider(prefer=""):
    """Return 'llm' when a key exists, '' when nothing is configured."""
    return "llm" if _api_key() else ""


def available():
    return bool(_api_key())


def _model(model=""):
    model = (model or "").strip()
    if model:
        return model
    for name in ("LLM_MODEL", "QWEN_TEXT_MODEL"):
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return "qwen-plus"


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


def _post(payload, timeout=60, stream=False):
    url = _endpoint()
    key = _api_key()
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


def _is_reasoning(name):
    return "reasoner" in (name or "").lower() or "thinking" in (name or "").lower()


def chat(messages, model="", temperature=0.7, max_tokens=None, json_mode=False,
         timeout=60, prefer=""):
    if not _api_key():
        raise RuntimeError("No API key configured")
    payload = {
        "model": _model(model),
        "messages": messages,
        "max_tokens": _max_tokens(max_tokens),
    }
    if not _is_reasoning(payload["model"]):
        payload["temperature"] = temperature
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    def run():
        with _post(payload, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
        return _content((data.get("choices") or [{}])[0].get("message"))

    return _with_retry(run)


def chat_stream(messages, model="", temperature=0.7, max_tokens=None, timeout=90,
                prefer=""):
    """Yield text deltas as they arrive.  SSE keeps replies feeling alive."""
    if not _api_key():
        raise RuntimeError("No API key configured")
    payload = {
        "model": _model(model),
        "messages": messages,
        "max_tokens": _max_tokens(max_tokens),
        "stream": True,
    }
    if not _is_reasoning(payload["model"]):
        payload["temperature"] = temperature

    def stream():
        response = _post(payload, timeout=timeout, stream=True)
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
                    max_tokens=max_tokens, timeout=timeout)
        if text:
            yield text


def json_chat(messages, model="", max_tokens=300, timeout=60, prefer=""):
    raw = chat(messages, model=model, max_tokens=max_tokens, json_mode=True,
               timeout=timeout)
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
