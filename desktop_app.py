import sys
import os
import io
import threading
import time
import traceback

# Windowed (frozen) builds have no stdout; any stray print would kill a thread.
if getattr(sys, "frozen", False):
    os.chdir(os.path.dirname(sys.executable))
    try:
        _null_file = open(os.devnull, "w", encoding="utf-8", buffering=1)
        sys.stdout = _null_file
        sys.stderr = _null_file
    except Exception:
        sys.stdout = io.StringIO()
        sys.stderr = io.StringIO()

    def _thread_excepthook(args):
        try:
            traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback, file=sys.stderr)
        except Exception:
            pass

    def _main_excepthook(exc_type, exc_value, exc_tb):
        try:
            traceback.print_exception(exc_type, exc_value, exc_tb, file=sys.stderr)
        except Exception:
            pass

    threading.excepthook = _thread_excepthook
    sys.excepthook = _main_excepthook
else:
    try:
        print("[start] source mode")
    except Exception:
        pass

from pathlib import Path
from datetime import datetime
import hashlib
import json
import cost
import queue
import re
import urllib.error
import urllib.request

import webview

import llm_client
from memory_store import Memory
from voice_core import Voice

R = Path(__file__).resolve().parent
U = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "TalkToMe"
U.mkdir(parents=True, exist_ok=True)
S = U / "settings.json"

# Look -> gender.  Five classics, not a costume rack.
LOOK_META = {
    "classic": "female",
    "scholar": "female",
    "cozy": "female",
    "male_classic": "male",
    "male_mentor": "male",
    "male_evening": "male",
}
LOOK_ALIASES = {
    "mentor": "scholar",
    "storybook": "cozy",
    "creative": "classic",
    "outdoor": "classic",
    "evening": "classic",
}
COST_LABELS = {"thrifty": "Thrifty", "balanced": "Balanced", "quality": "Premium"}

# Layout is written in CSS pixels (1420 x 860).  pywebview sizes the window in
# device pixels, so on a 150% / 200% display a 1420 px window shows only ~710
# CSS px and the Talk button ends up off-screen.  Scale the window instead.
DESIGN_W, DESIGN_H = 1420, 860


def _screen_metrics():
    """(width, height, dpi_scale) in real device pixels."""
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        try:
            scale = ctypes.windll.user32.GetDpiForSystem() / 96.0
        except Exception:
            scale = 1.0
        width = ctypes.windll.user32.GetSystemMetrics(0)
        height = ctypes.windll.user32.GetSystemMetrics(1)
        return width, height, max(1.0, float(scale))
    except Exception:
        return 1920, 1080, 1.0


def _window_geometry():
    """Window size in device pixels plus whether it should start maximised."""
    width, height, scale = _screen_metrics()
    want_w, want_h = int(DESIGN_W * scale), int(DESIGN_H * scale)
    maximise = want_w >= width * 0.92 or want_h >= height * 0.88
    return (
        min(want_w, int(width * 0.95)),
        min(want_h, int(height * 0.90)),
        int(1120 * scale),
        int(700 * scale),
        maximise,
    )
COST_SETTINGS = {
    # max output tokens, how many past turns travel with each request, realtime tier
    "thrifty": {"max_tokens": 200, "turns": 8, "tier": "economy"},
    "balanced": {"max_tokens": 300, "turns": 12, "tier": "economy"},
    "quality": {"max_tokens": 460, "turns": 18, "tier": "quality"},
}

os.environ.pop("DASHSCOPE_API_KEY", None)
os.environ.pop("DEEPSEEK_API_KEY", None)
try:
    C = json.loads(S.read_text(encoding="utf-8"))
except Exception:
    C = {}

C["appearance"] = LOOK_ALIASES.get(str(C.get("appearance") or ""), C.get("appearance") or "classic")
if C["appearance"] not in LOOK_META:
    C["appearance"] = "classic"
C["companion"] = C.get("companion") if C.get("companion") in ("female", "male") else "female"
if LOOK_META[C["appearance"]] != C["companion"]:
    C["appearance"] = "classic" if C["companion"] == "female" else "male_classic"
C["voice_engine"] = C.get("voice_engine") if C.get("voice_engine") in ("qwen", "local") else "qwen"
C["cost_mode"] = C.get("cost_mode") if C.get("cost_mode") in COST_SETTINGS else "balanced"
if C.get("cost_mode") == "balanced" and C.get("conversation_model") == "quality":
    C["cost_mode"] = "quality"  # migrate the old setting
C["deepseek_model"] = "deepseek-reasoner" if C.get("deepseek_model") == "deepseek-reasoner" else "deepseek-chat"

SETTINGS_LOCK = threading.Lock()


def _save_file():
    with SETTINGS_LOCK:
        S.write_text(json.dumps(C, ensure_ascii=False, indent=2), encoding="utf-8")


def _bool(value, default=True):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).lower() not in ("0", "false", "no", "off", "")


def apply_config():
    dash = (C.get("api_key") or "").strip()
    deep = (C.get("deepseek_api_key") or "").strip()
    if dash:
        os.environ["DASHSCOPE_API_KEY"] = dash
    else:
        os.environ.pop("DASHSCOPE_API_KEY", None)
    if deep:
        os.environ["DEEPSEEK_API_KEY"] = deep
    else:
        os.environ.pop("DEEPSEEK_API_KEY", None)
    # "local" is the two-stage pipeline: the thinking happens either on Ollama
    # (free) or on DashScope, and Qwen only listens and speaks.  That stage is
    # also the only one where the voice can be coloured sentence by sentence,
    # because each line is synthesized separately.  "qwen" is the one-pass
    # realtime session: cheaper per turn, but the delivery is the model's own.
    if C.get("voice_engine") == "local":
        local_url = (C.get("local_url") or "").strip()
        if local_url:
            os.environ["DEEPSEEK_BASE_URL"] = local_url.rstrip("/") + "/v1/chat/completions"
            os.environ["DEEPSEEK_API_KEY"] = "ollama"      # Ollama does not check it
            os.environ["DEEPSEEK_MODEL"] = (C.get("local_model") or "qwen2.5:7b-instruct").strip()
            os.environ["LLM_PREFER"] = "deepseek"
        else:
            os.environ.pop("DEEPSEEK_BASE_URL", None)
            os.environ["LLM_PREFER"] = "dashscope"
    else:
        os.environ.pop("DEEPSEEK_BASE_URL", None)
        os.environ.pop("DEEPSEEK_API_KEY", None)
        os.environ["LLM_PREFER"] = "dashscope"

    os.environ["VOICE_ENGINE"] = C.get("voice_engine", "qwen")
    os.environ["COCO_GENDER"] = C.get("companion", "female")
    cost = COST_SETTINGS.get(C.get("cost_mode", "balanced"), COST_SETTINGS["balanced"])
    os.environ["LLM_MAX_TOKENS"] = str(cost["max_tokens"])
    os.environ["LLM_HISTORY_TURNS"] = str(cost["turns"])
    os.environ["REALTIME_MODEL"] = (
        "qwen-audio-3.1-realtime-plus" if cost["tier"] == "quality" else "qwen-audio-3.0-realtime-flash"
    )
    os.environ["TTS_MODEL"] = os.getenv("TTS_MODEL_OVERRIDE") or "cosyvoice-v3-flash"
    os.environ["ASR_MODEL"] = os.getenv("ASR_MODEL") or "qwen3-asr-flash"
    os.environ.setdefault("ASR_LANGUAGE", "en")
    os.environ["HUMAN_TONE"] = "1" if _bool(C.get("human_tone"), True) else "0"
    os.environ["NATURAL_PACING"] = "1" if _bool(C.get("natural_pacing"), True) else "0"
    os.environ["SOFT_INTERRUPT"] = "1" if _bool(C.get("soft_interrupt"), True) else "0"
    os.environ["SILENCE_GATING"] = "1" if _bool(C.get("silence_gating"), True) else "0"
    os.environ["SKIP_BACKCHANNEL"] = "1" if _bool(C.get("skip_backchannel"), True) else "0"
    os.environ["VOICE_SENSITIVITY"] = (C.get("mic_sensitivity") or "high").lower()
    level = (C.get("coco_level") or "steady").lower()
    os.environ["COCO_LEVEL"] = level if level in ("easy", "steady", "native") else "steady"
    voice = (C.get("coco_voice") or "").strip()
    DEAD_VOICES = {"longanqian_v3.6", "longanhuan_v3.6", "longanqian_v3.1", "longanqian",
                   "longanyang_v3.6", "longanyang_v3.1", "longshuo_v3.6", "longshuo",
                   # cosyvoice v2 voices: engine 418 on the v3 model.
                   "longwan_v2", "longxiaochun_v2", "longhua_v2", "loongbella_v2",
                   "longcheng_v2", "longshu_v2", "longyue_v2"}
    if voice in DEAD_VOICES:
        # Saved under a voice set the current model does not know.  Clearing it
        # lets _voice_candidates() pick the first live voice for this gender.
        voice = ""
        C.pop("coco_voice", None)
    if voice:
        os.environ["COCO_TTS_VOICE"] = voice
    else:
        os.environ.pop("COCO_TTS_VOICE", None)


apply_config()


class Api:
    def _model_label(self):
        engine = C.get("voice_engine", "qwen")
        cost = COST_LABELS.get(C.get("cost_mode", "balanced"), "Balanced")
        if engine == "qwen":
            tier = "3.1 Plus" if C.get("cost_mode") == "quality" else "3.0 Flash"
            return "Qwen one-pass · %s · %s" % (tier, cost)
        brain = (C.get("local_model") or "qwen-plus").strip() if (C.get("local_url") or "").strip() else "Qwen brain"
        return "%s + Qwen voice · %s" % (brain, cost)

    def _ready(self):
        has_dash = bool((C.get("api_key") or "").strip())
        if C.get("voice_engine") == "qwen":
            return has_dash, ("Ready" if has_dash else "Add a DashScope key — Qwen listens and speaks")
        if not has_dash:
            return False, "Add a DashScope key — Qwen does the listening and speaking"
        if (C.get("local_url") or "").strip():
            return True, "Ready · local brain"
        return True, "Ready"

    def app_status(self):
        ready, reason = self._ready()
        return {
            "ready": ready,
            "reason": reason,
            "engine": C.get("voice_engine", "deepseek"),
            "companion": C.get("companion", "female"),
            "cost": C.get("cost_mode", "balanced"),
            "label": self._model_label(),
            "has_dashscope": bool((C.get("api_key") or "").strip()),
            "has_deepseek": bool((C.get("deepseek_api_key") or "").strip()),
        }

    def get_settings(self):
        return {
            "api_key_saved": bool((C.get("api_key") or "").strip()),
            "deepseek_key_saved": bool((C.get("deepseek_api_key") or "").strip()),
            "appearance": C.get("appearance", "classic"),
            "companion": C.get("companion", "female"),
            "user_name": C.get("user_name", ""),
            "voice_engine": C.get("voice_engine", "qwen"),
            "cost_mode": C.get("cost_mode", "balanced"),
            "deepseek_model": C.get("deepseek_model", "deepseek-chat"),
            "local_url": C.get("local_url", ""),
            "local_model": C.get("local_model", "qwen2.5:7b-instruct"),
            "human_tone": _bool(C.get("human_tone"), True),
            "natural_pacing": _bool(C.get("natural_pacing"), True),
            "soft_interrupt": _bool(C.get("soft_interrupt"), True),
            "silence_gating": _bool(C.get("silence_gating"), True),
            "skip_backchannel": _bool(C.get("skip_backchannel"), True),
            "coco_level": C.get("coco_level", "steady"),
            "voice_locked": bool((C.get("coco_voice") or "").strip()),
            "model_label": self._model_label(),
            "ready": self._ready()[0],
        }

    def save_settings(self, patch=None, *legacy):
        """Accept one settings object.  Empty key fields mean 'keep the saved key'."""
        if not isinstance(patch, dict):
            patch = {}
        old_engine = C.get("voice_engine")
        old_gender = C.get("companion")
        old_appearance = C.get("appearance")

        for key in ("api_key", "deepseek_api_key"):
            value = str(patch.get(key) or "").strip()
            if value:
                C[key] = value
        if "user_name" in patch:
            C["user_name"] = str(patch.get("user_name") or "").strip()[:40]
        if patch.get("companion") in ("female", "male"):
            C["companion"] = patch["companion"]
        if patch.get("appearance") in LOOK_META:
            C["appearance"] = patch["appearance"]
        if LOOK_META.get(C["appearance"]) != C["companion"]:
            C["appearance"] = "classic" if C["companion"] == "female" else "male_classic"
        if patch.get("voice_engine") in ("qwen", "local"):
            C["voice_engine"] = patch["voice_engine"]
        if patch.get("cost_mode") in COST_SETTINGS:
            C["cost_mode"] = patch["cost_mode"]
        if "local_url" in patch:
            C["local_url"] = str(patch.get("local_url") or "").strip()[:120]
        if "local_model" in patch:
            C["local_model"] = str(patch.get("local_model") or "").strip()[:60]
        if "deepseek_model" in patch:
            C["deepseek_model"] = "deepseek-reasoner" if patch.get("deepseek_model") == "deepseek-reasoner" else "deepseek-chat"
        for key in ("human_tone", "natural_pacing", "soft_interrupt", "silence_gating", "skip_backchannel"):
            if key in patch:
                C[key] = _bool(patch.get(key), True)
        if patch.get("mic_sensitivity") in ("high", "normal", "low"):
            C["mic_sensitivity"] = patch["mic_sensitivity"]
        if patch.get("coco_level") in ("easy", "steady", "native"):
            C["coco_level"] = patch["coco_level"]

        old_voice = C.get("coco_voice")
        old_level = C.get("coco_level", "steady")
        old_sens = C.get("mic_sensitivity", "high")
        wanted = str(patch.get("coco_voice") or "").strip()
        if wanted and len(wanted) <= 40 and all(ch.isalnum() or ch in "._-" for ch in wanted):
            C["coco_voice"] = wanted

        if C["companion"] != old_gender:
            C.pop("coco_voice", None)  # never carry a female voice onto the male Coco
        _save_file()
        apply_config()
        V.set_name(C.get("user_name", ""))
        if (C.get("voice_engine") != old_engine or C.get("companion") != old_gender
                or C.get("coco_voice") != old_voice or C.get("coco_level", "steady") != old_level
                or C.get("mic_sensitivity", "high") != old_sens):
            # The realtime session bakes its instructions in at connect time, so a new
            # level/voice has to reconnect; restart invisibly if she was listening.
            was_live = bool(V.run)
            V.stop(quiet=True)
            if was_live and self._ready()[0]:
                V.start()
        ok, reason = self._ready()
        return {"ok": ok, "reason": reason, "label": self._model_label()}

    def save_appearance(self, appearance):
        appearance = str(appearance or "")
        if appearance not in LOOK_META:
            return {"ok": False, "error": "Unknown look"}
        C["appearance"] = appearance
        C["companion"] = LOOK_META[appearance]
        C.pop("coco_voice", None)
        _save_file()
        apply_config()
        V.stop(quiet=True)
        return {"ok": True, "companion": C["companion"]}

    def remove_api_key(self, kind="dashscope"):
        V.stop(quiet=True)
        if kind == "deepseek":
            C.pop("deepseek_api_key", None)
        else:
            C.pop("api_key", None)
        _save_file()
        apply_config()
        return {"ok": True}

    def test_voice(self):
        return V.preview_voice()

    def usage(self):
        """Running total for the settings sheet."""
        return cost.plain()

    def reset_usage(self):
        return cost.reset()

    # ── window chrome (the app draws its own top bar) ──────────────────
    def win_drag(self):
        """Start a drag loop that follows the cursor on its own thread.

        The old version handed the mousedown to the OS with WM_NCLBUTTONDOWN,
        but the WebView keeps the mouse captured, so the caption drag never
        began and the window would not move.  Here we poll the cursor and
        push the window with SetWindowPos, which does not care who owns the
        capture.  Loops until the left button is released.
        """
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            hwnd = _hwnd()
            if not hwnd:
                return {"ok": False, "error": "no window"}

            if u.IsZoomed(wintypes.HWND(hwnd)):          # 最大化时先还原，再拖
                u.ShowWindow(wintypes.HWND(hwnd), 9)
                for _ in range(20):                      # 等还原动画落地，否则位置会被系统覆盖
                    time.sleep(0.02)
                    if not u.IsZoomed(wintypes.HWND(hwnd)):
                        break
                time.sleep(0.12)

            pt = wintypes.POINT()
            u.GetCursorPos(ctypes.byref(pt))
            rect = wintypes.RECT()
            u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
            off_x, off_y = pt.x - rect.left, pt.y - rect.top

            SWP = 0x0001 | 0x0004 | 0x0010               # NOSIZE | NOZORDER | NOACTIVATE

            def loop():
                while u.GetAsyncKeyState(0x01) & 0x8000:   # 左键还按着
                    p = wintypes.POINT()
                    u.GetCursorPos(ctypes.byref(p))
                    u.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(0),
                                   p.x - off_x, p.y - off_y, 0, 0, SWP)
                    time.sleep(0.008)

            threading.Thread(target=loop, daemon=True).start()
            return {"ok": True}
        except Exception:
            traceback.print_exc()
            return {"ok": False}

    def win_min(self):
        try:
            ctypes_window = __import__("ctypes").windll.user32
            hwnd = _hwnd()
            if hwnd:
                ctypes_window.ShowWindow(hwnd, 6)          # SW_MINIMIZE
        except Exception:
            traceback.print_exc()
        return {"ok": True}

    def win_max(self):
        try:
            u = __import__("ctypes").windll.user32
            hwnd = _hwnd()
            if hwnd:
                u.ShowWindow(hwnd, 9 if u.IsZoomed(hwnd) else 3)   # restore / maximise
        except Exception:
            traceback.print_exc()
        return {"ok": True}

    def win_close(self):
        try:
            u = __import__("ctypes").windll.user32
            hwnd = _hwnd()
            if hwnd:
                u.PostMessageW(hwnd, 0x0010, 0, 0)         # WM_CLOSE
        except Exception:
            traceback.print_exc()
        return {"ok": True}

    def mic_test(self, seconds=4):
        try:
            return V.mic_test(seconds)
        except Exception as ex:
            traceback.print_exc()
            return {"ok": False, "error": str(ex)}

    def start_voice(self):
        try:
            return V.start()
        except Exception as ex:
            traceback.print_exc()
            return {"ok": False, "error": str(ex)}

    def stop_voice(self):
        return V.stop()

    def set_typing(self, flag=True):
        """Composer open/closed: pause or resume the microphone."""
        try:
            return V.set_typing(flag)
        except Exception as ex:
            traceback.print_exc()
            return {"ok": False, "error": str(ex)}

    def memory_review(self):
        return M.review()

    def delete_learning_item(self, item_id):
        result = M.delete_learning_item(item_id)
        if result.get("ok"):
            V.live_words.rows = [x for x in V.live_words.rows if int(x.get("id") or 0) != int(item_id)]
            V.live_words.seen = {str(x.get("lemma") or "").lower() for x in V.live_words.rows}
            V.live_words._publish()
        return result

    def delete_live_word(self, index=0, term=""):
        return V.live_words.delete_item(index, term)

    def add_manual_live_word(self, text):
        return V.live_words.add_manual(text)

    def speak_live_word(self, text):
        return V.speak_term(text)

    def lookup_text(self, text):
        term = " ".join(str(text or "").strip().split())[:120]
        if not term:
            return {"ok": False, "error": "Select a word or phrase."}
        item = {
            "term": term, "lemma": term.lower(), "kind": "expression" if " " in term else "word",
            "pronunciation": "", "pos": "", "meaning": "", "meaning_zh": "", "example": "", "source": "lookup",
        }
        try:
            card = V.live_words._request_card(item, M.context()) or {}
            card.update({"ok": True, "term": term})
            return card
        except Exception as ex:
            return {"ok": False, "error": "Lookup failed: %s" % ex}

    def writing_assist(self, text):
        raw = str(text or "").strip()
        if not raw:
            return {"ok": False, "error": "Type something first."}
        if not llm_client.provider():
            return {"ok": False, "error": "API key required"}
        prompt = (
            "Rewrite this English so it sounds like a relaxed native speaker, keeping the exact meaning and "
            "technical terms. Return only the rewritten sentence, no explanation.\n\n" + raw
        )
        try:
            revised = llm_client.chat(
                [{"role": "user", "content": prompt}], temperature=0.2, max_tokens=260, timeout=25
            )
            return {"ok": True, "original": raw, "revised": revised}
        except Exception as ex:
            return {"ok": False, "error": "Writing assist failed: %s" % ex}

    def simplify_text(self, text):
        """Restate one line of Coco's English in plain, learner-friendly English."""
        raw = " ".join(str(text or "").split())
        if not raw:
            return {"ok": False, "error": "Nothing to simplify."}
        if len(raw) > 600:
            raw = raw[:600]
        prompt = (
            "Rewrite this spoken English line so that a Chinese learner at B1 understands it instantly.\n"
            "Rules: keep the same meaning and the same personality; use only common everyday words; no idioms, "
            "no slang, no phrasal verbs a learner would miss; at most 18 words, at most two sentences; keep it "
            "spoken, not written. Return only the rewritten line, no quotes, no explanation.\n\n" + raw
        )
        try:
            simple = llm_client.chat(
                [{"role": "user", "content": prompt}], temperature=0.3, max_tokens=120, timeout=20
            )
            simple = " ".join((simple or "").strip().strip('"').split())
            if not simple:
                return {"ok": False, "error": "Could not simplify that line."}
            return {"ok": True, "text": simple}
        except Exception as ex:
            return {"ok": False, "error": "Simplify failed: %s" % ex}

    def send_text_message(self, text):
        return V.send_text(text)

    def add_selected_live_word(self, text):
        raw = " ".join(str(text or "").strip().split())
        if not raw:
            return {"ok": False, "error": "No text selected."}
        irregular = {
            "broke": "break", "broken": "break", "went": "go", "gone": "go", "ran": "run", "made": "make",
            "took": "take", "taken": "take", "wrote": "write", "written": "write", "spoke": "speak",
            "spoken": "speak", "came": "come", "saw": "see", "seen": "see", "gave": "give", "given": "give",
            "got": "get", "thought": "think", "bought": "buy", "brought": "bring", "felt": "feel",
            "found": "find", "left": "leave", "lost": "lose", "met": "meet", "paid": "pay", "said": "say",
            "sold": "sell", "sent": "send", "sat": "sit", "stood": "stand", "told": "tell",
            "understood": "understand", "wore": "wear", "worn": "wear", "won": "win",
        }

        def lemma(word):
            low = word.lower()
            if low in irregular:
                return irregular[low]
            if low.endswith("ied") and len(low) > 4:
                return low[:-3] + "y"
            if low.endswith("ing") and len(low) > 5:
                stem = low[:-3]
                if len(stem) > 2 and stem[-1] == stem[-2]:
                    stem = stem[:-1]
                if stem.endswith(("at", "iz", "bl")):
                    stem += "e"
                return stem
            if low.endswith("ed") and len(low) > 4:
                stem = low[:-2]
                if stem.endswith("i"):
                    return stem[:-1] + "y"
                if len(stem) > 2 and stem[-1] == stem[-2]:
                    stem = stem[:-1]
                if stem.endswith(("at", "iz")):
                    stem += "e"
                return stem
            return low

        parts = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?|[^A-Za-z]+", raw)
        base = "".join(
            lemma(x) if re.fullmatch(r"[A-Za-z]+(?:'[A-Za-z]+)?", x) else x for x in parts
        ).strip().lower()
        base = re.sub(r"^(?:am|is|are|was|were|be|been|being)\s+", "", base)
        base = re.sub(r"\s+(?:it|this|that|them)$", "", base).strip()
        try:
            base = V.live_words._resolve(base) or base
        except Exception:
            pass
        result = V.live_words.manual_from_command("add " + base + " to live words")
        return {"ok": bool(result.get("saved")), "term": result.get("term") or base, "selected": raw}

    # ------------------------------------------------------------ conversations
    def _conversation_title(self, path):
        raw = path.stem.replace("Talk_To_Me_", "")
        for pattern in ("%Y-%m-%d_%H-%M-%S", "%Y-%m-%d_%H:%M:%S"):
            try:
                return datetime.strptime(raw, pattern).strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass
        return raw.replace("_", " ")

    def _clean_topic_tags(self, tags, text=""):
        banned = {
            "that's", "thats", "it's", "its", "i'd love", "great word", "great question", "sounds good",
            "sounds great", "see how", "much technology", "day treating", "fascinating evolution",
            "parts together", "like", "list", "word", "words", "conversation", "qwen audio", "model",
            "technology",
        }
        out = []
        low = (text or "").lower()
        aliases = {
            "taylor welded blank": "Taylor Welded Blank", "taylor welded blanks": "Taylor Welded Blank",
            "laser welding": "Laser Welding", "aluminum joining": "Aluminum Joining",
            "aluminium joining": "Aluminum Joining", "seven seat cars": "Seven-seat Cars",
            "seven-seat cars": "Seven-seat Cars", "battery swapping": "Battery Swapping",
            "giga casting": "Giga Casting", "live words": "Live Words",
        }
        for key, label in aliases.items():
            if key in low and label not in out:
                out.append(label)
        for value in tags or []:
            tag = " ".join(str(value).replace("’", "'").strip(" .,:;!?-").split())
            low_tag = tag.lower()
            if not tag or low_tag in banned or "'s" in low_tag or low_tag.startswith(("i ", "i'", "you ", "we ", "they ", "that ", "this ")):
                continue
            if len(tag) < 4 or len(tag.split()) > 4:
                continue
            if low_tag not in {x.lower() for x in out}:
                out.append(tag)
            if len(out) >= 2:
                break
        return out

    def _local_topic_tags(self, text):
        low = (text or "").lower()
        known = [
            "taylor welded blank", "taylor welded blanks", "laser welding", "aluminum joining",
            "aluminium joining", "seven seat cars", "seven-seat cars", "battery swapping",
            "giga casting", "live words",
        ]
        return self._clean_topic_tags([x for x in known if x in low], text)

    def _ai_topic_tags(self, clean):
        if not llm_client.provider():
            return []
        transcript = "\n".join("%s: %s" % (role, text) for role, text in clean)
        if len(transcript) > 6000:
            transcript = transcript[-6000:]
        prompt = (
            "Extract ONLY the main subjects that help someone recognise this conversation. Return a JSON "
            "array of 0-3 short English topic labels. Do not fill a quota; [] is fine. A topic is a technology, "
            "product, activity, place, work, person or concrete field discussed substantively. Never return "
            "filler, reactions, compliments, vocabulary commands, or generic phrases.\n\nConversation:\n" + transcript
        )
        try:
            tags = llm_client.json_chat(
                [{"role": "user", "content": prompt}], max_tokens=80, timeout=20
            )
            if not isinstance(tags, list):
                return []
            out = []
            for value in tags:
                tag = " ".join(str(value).strip().split())
                if tag and tag.lower() not in {x.lower() for x in out} and len(tag) >= 3:
                    out.append(tag)
            return out[:3]
        except Exception:
            return []

    def _conversation_keywords(self, path):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return []
        stored = []
        for line in text.splitlines():
            if line.startswith("- Topics:"):
                stored = [x.strip() for x in line.split(":", 1)[1].split("·") if x.strip()]
        body = "\n".join(
            line for line in text.splitlines()
            if not line.startswith(("# ", "- Model:", "- User:", "- Keywords:", "- Topics:", "## "))
        )
        return self._local_topic_tags(body) or self._clean_topic_tags(stored, body)

    def list_conversations(self):
        root = U / "Conversations"
        if not root.exists():
            return []
        rows = []
        for path in root.glob("*/*.md"):
            try:
                rows.append({
                    "id": str(path.relative_to(root)).replace("\\", "/"),
                    "title": self._conversation_title(path),
                    "keywords": self._conversation_keywords(path),
                    "modified": path.stat().st_mtime,
                })
            except Exception:
                pass
        rows.sort(key=lambda x: x["modified"], reverse=True)
        return rows[:100]

    def delete_conversation(self, conversation_id):
        root = (U / "Conversations").resolve()
        path = (root / str(conversation_id)).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            return {"ok": False, "error": "Invalid conversation path."}
        if not path.is_file() or path.suffix.lower() != ".md":
            return {"ok": False, "error": "Conversation not found."}
        title = self._conversation_title(path)
        try:
            parent = path.parent
            path.unlink()
            try:
                if parent != root and not any(parent.iterdir()):
                    parent.rmdir()
            except Exception:
                pass
            return {"ok": True, "title": title}
        except Exception as ex:
            return {"ok": False, "error": "Could not delete conversation: %s" % ex}

    def open_conversation(self, conversation_id):
        root = (U / "Conversations").resolve()
        path = (root / str(conversation_id)).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            return {"ok": False, "error": "Invalid conversation path."}
        if not path.is_file() or path.suffix.lower() != ".md":
            return {"ok": False, "error": "Conversation not found."}
        text = path.read_text(encoding="utf-8", errors="replace")
        turns, role, buf = [], None, []

        def flush():
            if role and buf:
                body = "\n".join(buf).strip()
                if body:
                    turns.append({"role": "coco" if role == "Coco" else "you", "text": body})

        for line in text.splitlines():
            if line.startswith("## "):
                flush()
                role = line[3:].strip()
                buf = []
            elif role is not None:
                buf.append(line)
        flush()
        return {"ok": True, "title": path.stem, "turns": turns}

    def save_conversation(self, turns):
        clean = []
        for item in turns or []:
            if not isinstance(item, dict):
                continue
            role = "Coco" if str(item.get("role", "")).lower() == "coco" else (C.get("user_name") or "You")
            text = str(item.get("text", "")).strip()
            if text:
                clean.append((role, text))
        if not clean:
            return {"ok": False, "error": "No conversation to save."}
        now = datetime.now()
        folder = U / "Conversations" / now.strftime("%Y-%m-%d")
        folder.mkdir(parents=True, exist_ok=True)
        signature = hashlib.sha256(
            json.dumps(clean, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        for old in folder.glob("*.md"):
            try:
                if ("- Digest: " + signature) in old.read_text(encoding="utf-8", errors="replace")[:800]:
                    return {"ok": True, "path": str(old), "date": now.strftime("%Y-%m-%d"), "duplicate": True}
            except Exception:
                pass
        path = folder / ("Talk_To_Me_%s.md" % now.strftime("%Y-%m-%d_%H-%M-%S"))
        joined = " ".join(text for _, text in clean)
        keywords = self._local_topic_tags(joined) or self._clean_topic_tags(self._ai_topic_tags(clean), joined)
        lines = [
            "# Talk To Me Conversation · %s" % now.strftime("%Y-%m-%d %H:%M:%S"), "",
            "- Model: %s" % self._model_label(),
            "- User: %s" % (C.get("user_name") or "You"),
            "- Digest: %s" % signature,
            "- Topics: %s" % " · ".join(keywords), "",
        ]
        for role, text in clean:
            lines.extend(["## %s" % role, "", text, ""])
        path.write_text("\n".join(lines), encoding="utf-8")
        return {"ok": True, "path": str(path), "date": now.strftime("%Y-%m-%d")}


E = queue.Queue()
M = Memory(U / "coco_memory.db")
V = Voice(M, E, C.get("user_name", ""))
V.on_voice = lambda voice: _remember_voice(voice)


def _remember_voice(voice):
    voice = (voice or "").strip()
    if not voice:
        return
    C["coco_voice"] = voice
    try:
        _save_file()
    except Exception as ex:
        print("[voice] could not persist voice:", repr(ex))


A = Api()
W = None


def pump():
    mapping = {
        "status": "setStatus", "turn_start": "startTurn", "live": "setLiveTurn", "done": "commitTurn",
        "words_full": "setWords", "manual_word_missing": "manualWordMissing",
        "manual_word_saved": "manualWordSaved", "manual_word_deleted": "manualWordDeleted",
        "manual_word_delete_missing": "manualWordDeleteMissing", "system": "setSystem",
        "stopped": "onStopped", "audio_device": "setAudioDevice",
        "level": "setLevel", "cost": "setUsage",
    }
    while W:
        try:
            event = E.get(timeout=0.1)
            fn = mapping.get(event[0])
            if fn:
                W.evaluate_js("window.talkToMe.%s(%s)" % (
                    fn, ",".join(json.dumps(x, ensure_ascii=False) for x in event[1:]),
                ))
        except queue.Empty:
            pass
        except Exception:
            pass


def _hwnd():
    """Live handle of the app window, or 0."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = wintypes.HWND
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        return int(user32.FindWindowW(None, "Talk To Me") or 0)
    except Exception:
        return 0


def _paint_window_chrome():
    """Give the window the Coco icon and a dark native caption.

    pywebview exposes neither an icon nor a caption-colour argument on Windows,
    so both are pushed straight onto the window handle once it exists:
      * WM_SETICON      -> caption button and taskbar entry
      * DwmSetWindowAttribute -> dark title bar tinted to the app background,
                                  so the OS strip stops reading as a white band
    """
    ico = R / "assets/coco.ico"
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        dwm = ctypes.windll.dwmapi
        user32.FindWindowW.restype = wintypes.HWND
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.LoadImageW.restype = wintypes.HANDLE

        hwnd = 0
        for _ in range(80):
            hwnd = user32.FindWindowW(None, "Talk To Me")
            if hwnd:
                break
            time.sleep(0.25)
        if not hwnd:
            print("[chrome] window handle not found")
            return

        # ── icon ────────────────────────────────────────────────────────
        # Only the big icon is set (taskbar + Alt-Tab + Explorer).  The small
        # caption slot is deliberately cleared: the window header already shows
        # Coco, and a second avatar a few pixels above it just looks stacked.
        if ico.exists():
            LR_LOADFROMFILE, IMAGE_ICON, WM_SETICON = 0x10, 1, 0x0080
            SM_CXICON = 11
            big = user32.GetSystemMetrics(SM_CXICON) or 32
            user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                            wintypes.WPARAM, wintypes.LPARAM]
            handle = user32.LoadImageW(None, str(ico), IMAGE_ICON, big, big, LR_LOADFROMFILE)
            if handle:
                user32.SendMessageW(wintypes.HWND(hwnd), WM_SETICON,
                                    wintypes.WPARAM(1), wintypes.LPARAM(handle))
            # A transparent 16px icon rather than a null handle: null makes
            # Windows fall back to the class icon, which is how the avatar kept
            # reappearing in the caption.
            blank = R / "assets/_blank.ico"
            small = user32.LoadImageW(None, str(blank), IMAGE_ICON, 16, 16, LR_LOADFROMFILE) \
                if blank.exists() else 0
            user32.SendMessageW(wintypes.HWND(hwnd), WM_SETICON,
                                wintypes.WPARAM(0), wintypes.LPARAM(small))

        # ── dark caption, tinted to the app background ──────────────────
        def dwm_set(attr, raw):
            value = ctypes.c_uint(raw)
            try:
                return dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), ctypes.c_uint(attr),
                    ctypes.byref(value), ctypes.sizeof(value))
            except Exception:
                return -1

        CAPTION_BG = 0x0007090B      # COLORREF, #0B0907 — the app's top edge
        CAPTION_FG = 0x00E3ECF2      # COLORREF, #F2ECE3
        dwm_set(20, 1)               # DWMWA_USE_IMMERSIVE_DARK_MODE
        dwm_set(19, 1)               # same, older Windows 10 builds
        dwm_set(35, CAPTION_BG)      # DWMWA_CAPTION_COLOR
        dwm_set(36, CAPTION_FG)      # DWMWA_TEXT_COLOR
        dwm_set(34, CAPTION_BG)      # DWMWA_BORDER_COLOR

        # ── drop the caption itself ─────────────────────────────────────
        # WS_CAPTION is only the title text and buttons.  Strip it and keep
        # WS_THICKFRAME, and Windows still gives us edge resizing, Aero snap
        # and the drop shadow — the top strip simply stops existing, while the
        # app's own header takes its place.
        GWL_STYLE, WS_CAPTION, WS_THICKFRAME, WS_SYSMENU = -16, 0x00C00000, 0x00040000, 0x00080000
        WS_MINIMIZEBOX, WS_MAXIMIZEBOX, WS_CLIPCHILDREN = 0x00020000, 0x00010000, 0x02000000
        user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        style = user32.GetWindowLongPtrW(wintypes.HWND(hwnd), GWL_STYLE)
        style = (style & ~WS_CAPTION) | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
        user32.SetWindowLongPtrW(wintypes.HWND(hwnd), GWL_STYLE, style)
        SWP = 0x0002 | 0x0001 | 0x0004 | 0x0020   # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED
        user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(0), 0, 0, 0, 0, SWP)

        # The child WebView keeps its pre-strip size until a real WM_SIZE
        # arrives, which pushed the header controls off screen — nudge 1px.
        rect = wintypes.RECT()
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        NOZ = 0x0004
        user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(0), rect.left, rect.top, w, h + 1, NOZ)
        user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(0), rect.left, rect.top, w, h, NOZ)
    except Exception as ex:
        print("[chrome] could not style window:", repr(ex))


def shutdown():
    try:
        V.stop(quiet=True)
    except Exception:
        pass
    os._exit(0)


if __name__ == "__main__":
    try:
        win_w, win_h, min_w, min_h, maximise = _window_geometry()
        print("[start] window %sx%s (min %sx%s) maximise=%s" % (win_w, win_h, min_w, min_h, maximise))
        W = webview.create_window(
            "Talk To Me", (R / "app_ui/index.html").as_uri(), js_api=A,
            width=win_w, height=win_h, min_size=(min_w, min_h),
        )
        W.events.closed += shutdown

        def _fit():
            time.sleep(1.0)
            if not maximise:
                return
            try:
                W.maximize()
            except Exception as ex:
                print("[start] maximise failed:", repr(ex))

        threading.Thread(target=_paint_window_chrome, daemon=True).start()
        threading.Thread(target=pump, daemon=True).start()
        if maximise:
            threading.Thread(target=_fit, daemon=True).start()
        print("[start] calling webview.start()")
        webview.start(debug=False, private_mode=True)
    except Exception as ex:
        traceback.print_exc()
        print("[start] webview failed:", ex)
        raise
    shutdown()
