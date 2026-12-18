"""What a conversation costs, in yuan.

Three meters, because three different things are billed:

    listening   qwen3-asr-flash, by second of audio
    thinking    text tokens — nothing at all when Ollama does it
    speaking    cosyvoice, by character

The one-pass engine does not use any of those; it bills audio tokens in and
out, so it gets its own two meters.

These are list prices as of 2026-12, kept here so a price change is one edit.
Everything this module produces is an estimate — the bill of record is the
DashScope console, which also knows about discounts this cannot see.
"""

import json
import os
import threading
import time

# --- list prices -----------------------------------------------------------
ASR_PER_SEC = 0.00022              # qwen3-asr-flash, 元/秒
TTS_PER_CHAR = 1.0 / 10000         # cosyvoice-v3-flash, 元/字符
LLM_IN_PER_TOKEN = 1.2 / 1e6       # flash 级输入
LLM_OUT_PER_TOKEN = 7.2 / 1e6      # flash 级输出
RT_IN_PER_TOKEN = 6.0 / 1e6        # one-pass 输入音频
RT_OUT_PER_TOKEN = 12.0 / 1e6      # one-pass 输出音频
RT_TOKENS_PER_SEC = 25             # 每秒音频折合的 token 数

STORE = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                     "TalkToMe", "usage.json")
KEEP_TURNS = 60
# Re-entrant on purpose: end_turn() closes a turn while still holding the lock
# and then asks plain() for the snapshot.
_lock = threading.RLock()


def _empty():
    return dict(total=0.0, turns=[], asr_seconds=0.0, tts_chars=0,
                tokens_in=0, tokens_out=0, rt_in_seconds=0.0, rt_out_seconds=0.0)


def _load():
    try:
        with open(STORE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return _empty()
    base = _empty()
    base.update({k: v for k, v in data.items() if k in base})
    return base


_data = _load()
_turn = dict(asr_seconds=0.0, tts_chars=0, tokens_in=0, tokens_out=0,
             rt_in_seconds=0.0, rt_out_seconds=0.0)


def _blank_turn():
    return dict(asr_seconds=0.0, tts_chars=0, tokens_in=0, tokens_out=0,
                rt_in_seconds=0.0, rt_out_seconds=0.0)


def _cost_of(counts):
    return (counts["asr_seconds"] * ASR_PER_SEC
            + counts["tts_chars"] * TTS_PER_CHAR
            + counts["tokens_in"] * LLM_IN_PER_TOKEN
            + counts["tokens_out"] * LLM_OUT_PER_TOKEN
            + counts["rt_in_seconds"] * RT_TOKENS_PER_SEC * RT_IN_PER_TOKEN
            + counts["rt_out_seconds"] * RT_TOKENS_PER_SEC * RT_OUT_PER_TOKEN)


def _save():
    try:
        os.makedirs(os.path.dirname(STORE), exist_ok=True)
        tmp = STORE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STORE)
    except Exception as ex:                      # never let bookkeeping break a chat
        print("[cost] could not persist:", repr(ex))


# --- meters ----------------------------------------------------------------
def begin_turn():
    global _turn
    with _lock:
        _turn = _blank_turn()


def note_asr(seconds):
    if seconds <= 0:
        return
    with _lock:
        _turn["asr_seconds"] += seconds


def note_tts(chars):
    if chars <= 0:
        return
    with _lock:
        _turn["tts_chars"] += chars


def note_llm(prompt_chars, reply_chars):
    """Token counts are not exposed by the streaming call, so estimate them."""
    with _lock:
        _turn["tokens_in"] += int(prompt_chars / 3.2)
        _turn["tokens_out"] += int(reply_chars / 3.6)


def note_realtime(seconds_in=0.0, seconds_out=0.0):
    with _lock:
        _turn["rt_in_seconds"] += max(0.0, seconds_in)
        _turn["rt_out_seconds"] += max(0.0, seconds_out)


def turn_cost():
    with _lock:
        return _cost_of(_turn)


def end_turn():
    """Close the turn, fold it into the running total, return the snapshot."""
    with _lock:
        cost = _cost_of(_turn)
        if cost > 0:
            for key, value in _turn.items():
                _data[key] = _data.get(key, 0) + value
            _data["total"] = _data.get("total", 0.0) + cost
            _data["turns"] = (_data.get("turns") or [])[-(KEEP_TURNS - 1):] + [
                {"at": time.strftime("%m-%d %H:%M"), "cost": round(cost, 5)}
            ]
            _save()
        snapshot = plain()
    return snapshot


def plain():
    with _lock:
        turns = list(_data.get("turns") or [])
        total = _data.get("total", 0.0)
        today = time.strftime("%m-%d")
        day = sum(t["cost"] for t in turns if str(t.get("at", "")).startswith(today))
        return {
            "turn": round(_cost_of(_turn), 5),
            "total": round(total, 4),
            "today": round(day, 4),
            "count": len(turns),
            "last": round(turns[-1]["cost"], 5) if turns else 0.0,
            "asr_seconds": round(_data.get("asr_seconds", 0.0), 1),
            "tts_chars": int(_data.get("tts_chars", 0)),
        }


def reset():
    global _data
    with _lock:
        _data = _empty()
        _save()
        return plain()