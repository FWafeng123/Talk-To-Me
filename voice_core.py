"""Coco's voice engine.

Two ways to hold a conversation:

* deepseek  - Qwen listens (ASR) and speaks (TTS), DeepSeek does the thinking.
              This is the default: the best personality, lowest text cost.
* qwen      - Qwen-Audio realtime does listening + thinking + speaking in one
              websocket.  Lower latency, slightly less control over wording.

Both engines share the same persona, the same locked voice and the same
human-paced delivery, so switching engines never changes who Coco is.
"""

import asyncio
import base64
import json
import os
import queue
import random
import re
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from array import array
from collections import deque

import pyaudio
import websockets

import llm_client
from live_words import LiveWordScanner

RI, RO, CH = 16000, 24000, 512
HEADSET_WORDS = ("插孔", "jack", "headset", "headphone", "earphone", "earbuds", "buds", "airpods", "bluetooth",
                 "hands-free", "handsfree", "耳机")
SAPI_FEMALE = ("zira", "aria", "jenny", "sonia", "libby", "heera", "eva", "samantha", "hazel", "susan")
SAPI_MALE = ("david", "mark", "guy", "george", "james", "ryan", "christopher", "eric", "alex")
TTS_FEMALE = ("loongcally_v3", "loongcindy_v3", "loongannie_v3", "loongbeth_v3")
TTS_MALE = ("longanyang", "loongandy_v3")
# cosyvoice-v3 rejects the v2 voices with engine 418 "Invalid voice", so model
# and voice set have to move together.  Only these voices honour `instruction`;
# the English loong* ones are native-sounding but ignore it.
INSTRUCT_VOICES = {"longanyang"}
# The one-pass realtime endpoint has its own voice set; the longan* voices read
# English with a heavy accent, which is what made that mode sound robotic.
RT_FEMALE = ("loongeva_v3.6", "ava_v3.1", "emily_v3.1", "longanqian")
RT_MALE = ("loongjohn", "brian_v3.1", "eric_v3.1")
BACKCHANNEL = {"mm", "hmm", "mm-hm", "mm hm", "uh-huh", "uh huh", "yeah", "yep", "ok", "okay", "right", "sure"}


import emotion
import cost


def _resample(data, src, dst):
    """PCM16 mono resampler with an anti-alias stage on the way down.

    A plain linear pass from 44.1 kHz to 16 kHz folds everything above 8 kHz
    back into the speech band, which smears sibilants and measurably hurts ASR.
    """
    if src == dst or not data:
        return data
    try:
        import numpy as np
    except Exception:
        np = None
    if np is not None:
        raw = np.frombuffer(data[:len(data) // 2 * 2], dtype="<i2").astype(np.float32)
        if len(raw) < 2:
            return data
        x = raw
        k = 1
        if dst < src:
            k = max(1, int(round(src / float(dst))))
            if k > 1:
                pad = (-len(x)) % k
                if pad:
                    x = np.concatenate([x, np.zeros(pad, dtype=np.float32)])
                x = x.reshape(-1, k).mean(axis=1)
        n_out = max(1, int(len(x) * dst / float(src / k)))
        out = np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x)
        return np.clip(np.rint(out), -32768, 32767).astype("<i2").tobytes()
    samples = array("h")
    samples.frombytes(data[:len(data) // 2 * 2])
    count = len(samples)
    if count < 2:
        return data
    target = max(1, int(count * dst / src))
    step = (count - 1) / max(1, target - 1)
    out = array("h", bytes(2 * target))
    for i in range(target):
        pos = i * step
        left = int(pos)
        frac = pos - left
        right = left + 1 if left + 1 < count else left
        out[i] = int(samples[left] + (samples[right] - samples[left]) * frac)
    return out.tobytes()


def _peak(data):
    if not data:
        return 0
    samples = array("h")
    samples.frombytes(data[:len(data) // 2 * 2])
    if not samples:
        return 0
    return max(max(samples), -min(samples))


def short_audio_error(ex):
    text = str(ex)
    if "-9999" in text or "host error" in text.lower():
        return "Microphone unavailable · check headset / Windows mic access"
    if "-9996" in text or "invalid device" in text.lower():
        return "Audio device not found · check headset"
    if "-9997" in text or "sample rate" in text.lower():
        return "Audio format not supported by this device"
    return "Audio device error · check headset"


def _voice_log(msg):
    """One line per event in %LOCALAPPDATA%\\TalkToMe\\logs\\voice.log.

    Every turn that is captured, dropped or transcribed leaves a trace here, so
    "she didn't hear me" is answerable from the file instead of guesswork.
    """
    try:
        root = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "TalkToMe", "logs")
        os.makedirs(root, exist_ok=True)
        stamp = time.strftime("%H:%M:%S")
        with open(os.path.join(root, "voice.log"), "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (stamp, msg))
    except Exception:
        pass


class Gate:
    """Energy gate that follows the room instead of a fixed number.

    The old build used an absolute threshold (820 of 32768), which on this
    machine sits *above* normal speech because the array reports a digital
    near-zero floor and modest speech peaks.  Here the threshold is derived
    from the measured floor, so a quiet room gets a quiet gate.
    """

    def __init__(self, sensitivity="normal"):
        self.floor = 24.0
        self.peak_seen = 0.0
        self.sensitivity = sensitivity
        self.start_th = 150.0
        self.keep_th = 90.0

    def calibrate(self, peak):
        self.floor = float(peak) if self.floor is None else self.floor

    def feed(self, peak):
        peak = float(peak)
        # fast down, slow up: a fan switching on must not deafen her for long
        if peak < self.floor:
            self.floor = self.floor * 0.80 + peak * 0.20
        else:
            self.floor = self.floor * 0.995 + peak * 0.005
        self.peak_seen = max(self.peak_seen * 0.995, peak)
        mult = {"high": 2.5, "normal": 4.0, "low": 7.0}.get(self.sensitivity, 4.0)
        self.start_th = max(170.0, self.floor * mult)
        self.keep_th = max(95.0, self.start_th * 0.55)
        return self.start_th


class AudioIO:
    """Microphone + speaker on the current Windows default devices."""

    def __init__(self):
        self.p = self.mi = self.sp = None
        self.in_rate = RI
        self.out_rate = RO
        self.in_frames = CH
        self.mic_lock = threading.Lock()
        self.spk_lock = threading.Lock()
        self.info = {"input": "", "output": "", "kind": "speaker"}

    @staticmethod
    def fix_name(name):
        text = str(name or "")
        for enc in ("gbk", "cp936", "latin-1"):
            try:
                fixed = text.encode(enc).decode("utf-8")
                if fixed != text:
                    return fixed
            except Exception:
                pass
        return text

    @staticmethod
    def kind(name):
        low = (name or "").lower()
        return "headset" if any(word in low for word in HEADSET_WORDS) else "speaker"

    def _info(self, p, index, channels):
        try:
            info = p.get_device_info_by_index(index)
            if int(info.get(channels, 0)) > 0:
                return index, self.fix_name(info.get("name", "Audio device")), int(info.get("defaultSampleRate") or 48000)
        except Exception:
            pass
        return None

    def _candidates(self, p, kind, prefer=""):
        channels = "maxInputChannels" if kind == "input" else "maxOutputChannels"
        out = []
        if prefer:
            try:
                mme = p.get_default_host_api_info()["index"]
            except Exception:
                mme = None
            for i in range(p.get_device_count()):
                candidate = self._info(p, i, channels)
                if candidate and candidate[1] == prefer:
                    try:
                        if mme is not None and p.get_device_info_by_index(i)["hostApi"] != mme:
                            continue
                    except Exception:
                        pass
                    out.append(candidate)
                    break
        try:
            default = (p.get_default_input_device_info if kind == "input" else p.get_default_output_device_info)()
            candidate = self._info(p, int(default["index"]), channels)
            if candidate:
                out.append(candidate)
        except Exception:
            pass
        if not out:
            for i in range(p.get_device_count()):
                candidate = self._info(p, i, channels)
                if candidate:
                    out.append(candidate)
                    break
        seen, result = set(), []
        for candidate in out:
            if candidate[0] not in seen:
                seen.add(candidate[0])
                result.append(candidate)
        return result

    def _open_one(self, p, kind, prefer=""):
        want = RI if kind == "input" else RO
        last = None
        for index, name, native in self._candidates(p, kind, prefer):
            rates = (48000, native, 44100, want) if kind == "output" else (native, 48000, 44100, want)
            for rate in dict.fromkeys(rates):
                kwargs = dict(format=pyaudio.paInt16, channels=1, rate=rate)
                if kind == "input":
                    kwargs.update(input=True, frames_per_buffer=max(256, int(rate * CH / RI)), input_device_index=index)
                else:
                    kwargs.update(output=True, frames_per_buffer=max(256, int(rate * 0.1)), output_device_index=index)
                try:
                    return p.open(**kwargs), rate, name
                except Exception as ex:
                    last = ex
        raise last or RuntimeError("No audio device")

    def open(self, prefer="", prefer_out=""):
        if self.p:
            # A stop() may still be closing the previous stream in the background.
            try:
                self._close_nolock()
            except Exception:
                pass
            time.sleep(0.05)
        p = pyaudio.PyAudio()
        mi = None
        try:
            mi, in_rate, in_name = self._open_one(p, "input", prefer)
            sp, out_rate, out_name = self._open_one(p, "output", prefer_out)
        except Exception:
            try:
                if mi:
                    mi.close()
            except Exception:
                pass
            try:
                p.terminate()
            except Exception:
                pass
            raise
        self.p, self.mi, self.sp = p, mi, sp
        self.in_rate, self.out_rate = in_rate, out_rate
        self.in_frames = max(256, int(in_rate * CH / RI))
        self.info = {"input": in_name, "output": out_name, "kind": self.kind(out_name + " " + in_name)}
        print('[audio] mic="%s"@%s  out="%s"@%s' % (in_name, in_rate, out_name, out_rate))
        return self.info

    def open_output(self, prefer_out=""):
        """Speaker only — used when you type instead of talk (mic stays off)."""
        p = pyaudio.PyAudio()
        try:
            sp, out_rate, out_name = self._open_one(p, "output", prefer_out)
        except Exception:
            try:
                p.terminate()
            except Exception:
                pass
            raise
        self.p, self.mi, self.sp = p, None, sp
        self.out_rate = out_rate
        self.info = {"input": "", "output": out_name, "kind": self.kind(out_name)}
        print('[audio] out-only="%s"@%s' % (out_name, out_rate))
        return self.info

    def open_input(self, prefer=""):
        """Microphone only — used by the Settings → Test mic self-check."""
        p = pyaudio.PyAudio()
        try:
            mi, in_rate, in_name = self._open_one(p, "input", prefer)
        except Exception:
            try:
                p.terminate()
            except Exception:
                pass
            raise
        self.p, self.mi, self.sp = p, mi, None
        self.in_rate = in_rate
        self.in_frames = max(256, int(in_rate * CH / RI))
        self.info = {"input": in_name, "output": "", "kind": self.kind(in_name)}
        print('[audio] mic-only="%s"@%s' % (in_name, in_rate))
        return self.info

    def _close_nolock(self):
        mi, sp, p = self.mi, self.sp, self.p
        self.mi = self.sp = self.p = None
        for stream in (sp, mi):
            try:
                if stream and stream.is_active():
                    stream.stop_stream()
            except Exception:
                pass
            try:
                if stream:
                    stream.close()
            except Exception:
                pass
        try:
            if p:
                p.terminate()
        except Exception:
            pass

    def close(self):
        got = self.mic_lock.acquire(timeout=1.5)
        try:
            with self.spk_lock:
                self._close_nolock()
        finally:
            if got:
                self.mic_lock.release()

    def reopen(self):
        pin, pout = self.info.get("input", ""), self.info.get("output", "")
        self.close()
        time.sleep(0.8)
        try:
            return self.open(pin, pout)
        except Exception:
            time.sleep(0.5)
            return self.open()

    def read(self):
        with self.mic_lock:
            if not self.mi:
                raise IOError("Microphone closed")
            data = self.mi.read(self.in_frames, exception_on_overflow=False)
            rate = self.in_rate
        return _resample(data, rate, RI)

    def write(self, data):
        if self.out_rate != RO:
            data = _resample(data, RO, self.out_rate)
        with self.spk_lock:
            if not self.sp:
                return
            try:
                self.sp.write(data, exception_on_underflow=False)
            except TypeError:
                self.sp.write(data)

    def flush(self):
        with self.spk_lock:
            try:
                if self.sp and self.sp.is_active():
                    self.sp.stop_stream()
                    self.sp.start_stream()
            except Exception:
                pass

    def play_standalone(self, pcm):
        """Play a short sample without running the microphone."""
        p = pyaudio.PyAudio()
        stream = None
        try:
            stream, rate, name = self._open_one(p, "output", self.info.get("output", ""))
            stream.write(_resample(pcm, RO, rate) if rate != RO else pcm, exception_on_underflow=False)
            print('[preview] played on "%s"@%s' % (name, rate))
        finally:
            try:
                if stream and stream.is_active():
                    stream.stop_stream()
                if stream:
                    stream.close()
            except Exception:
                pass
            try:
                p.terminate()
            except Exception:
                pass


class Voice:
    def __init__(self, memory, emit, name=""):
        self.m = memory
        self.e = emit
        self.name = name
        self.audio = AudioIO()
        self.run = False
        self.text_only = False
        self.typing = False
        self.response = False
        self.generation = 0
        self.last_response = time.monotonic()
        self._level_at = 0.0
        self._spoke_at = 0.0
        self.ws = None
        self.loop = None
        self.current = None
        self.keepalive = False
        self.cancelled = set()
        self.reply_serial = 0
        self.authorized_response = False
        self.audio_devices = {"input": "", "output": "", "kind": "speaker"}
        self.live_words = LiveWordScanner(memory, emit)
        self.on_voice = None
        self.engine = (os.getenv("VOICE_ENGINE") or "deepseek").lower()
        self.gender = (os.getenv("COCO_GENDER") or "female").lower()
        self.human = os.getenv("HUMAN_TONE", "1") != "0"
        self.pacing = os.getenv("NATURAL_PACING", "1") != "0"
        self.soft_interrupt = os.getenv("SOFT_INTERRUPT", "1") != "0"
        self.gating = os.getenv("SILENCE_GATING", "1") != "0"
        self.skip_backchannel = os.getenv("SKIP_BACKCHANNEL", "1") != "0"
        self.max_tokens = int(os.getenv("LLM_MAX_TOKENS") or 320)
        self.history_turns = int(os.getenv("LLM_HISTORY_TURNS") or 12)
        self.hist = deque(maxlen=max(4, self.history_turns * 2))
        self.speak_rate = 0.92
        self.mood = emotion.EmotionState()
        self._mood_seen = False
        self.pipe_q = queue.Queue()
        self.speak_q = queue.Queue()
        self._speak_gen = 0
        self._partial = ""
        self._partial_lock = threading.Lock()
        self._tts_pre = {}
        self._tts_pre_lock = threading.Lock()
        self._speaking = False
        self._typed_pending = ""
        self._reply_committed = False
        self._status_at = time.monotonic()
        self._status_kind = "idle"
        self._last_audio_at = time.monotonic()
        self._instr_supported = None
        self._voice_fail = set()
        self._voice_fail_at = {}
        self._tts_sem = threading.Semaphore(2)
        self._asr_unsupported = set()

    # ------------------------------------------------------------------ basics
    def emit(self, *args):
        # Remember when the UI last received a state change: the watchdog uses it
        # to recover from a hung ASR/TTS call instead of sitting on "Listening…".
        if args and args[0] == "status":
            self._status_at = time.monotonic()
            self._status_kind = args[2] if len(args) > 2 else "idle"
        self.e.put(args)

    def set_name(self, name):
        self.name = (name or "").strip()

    def _announce(self, info):
        self.audio_devices = dict(info)
        self.emit("audio_device", info.get("kind", "speaker"), info.get("output", ""))

    def _active(self, generation):
        return self.run and generation == self.generation

    def _reload_config(self):
        self.engine = (os.getenv("VOICE_ENGINE") or "deepseek").lower()
        was = getattr(self, "gender", None)
        self.gender = (os.getenv("COCO_GENDER") or "female").lower()
        if was and was != self.gender:
            # A voice is locked per gender; switching Coco must not keep the old one.
            os.environ.pop("COCO_TTS_VOICE", None)
            self._voice_fail.clear()
            self._voice_fail_at.clear()
        self.human = os.getenv("HUMAN_TONE", "1") != "0"
        self.pacing = os.getenv("NATURAL_PACING", "1") != "0"
        self.soft_interrupt = os.getenv("SOFT_INTERRUPT", "1") != "0"
        self.gating = os.getenv("SILENCE_GATING", "1") != "0"
        self.skip_backchannel = os.getenv("SKIP_BACKCHANNEL", "1") != "0"
        try:
            self.max_tokens = max(80, int(os.getenv("LLM_MAX_TOKENS") or 320))
            self.history_turns = max(2, int(os.getenv("LLM_HISTORY_TURNS") or 12))
        except ValueError:
            self.max_tokens, self.history_turns = 320, 12
        self.hist = deque(list(self.hist)[-self.history_turns * 2:], maxlen=max(4, self.history_turns * 2))

    def start(self):
        if self.run:
            if not self.text_only:
                return {"ok": True}
            # typing session is running — switch to a real voice call
            self.stop(quiet=True)
            time.sleep(0.25)
        self._reload_config()
        dash = (os.getenv("DASHSCOPE_API_KEY") or "").strip()
        deep = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
        if not dash:
            return {"ok": False, "error": "DashScope key required · Qwen is %s's ears and voice" % self.persona_name}
        if self.engine not in ("qwen", "local") and not deep:
            return {"ok": False, "error": "No brain configured · add a key in Settings"}
        try:
            info = self.audio.open()
        except Exception as ex:
            print("[audio] open failed:", repr(ex))
            return {"ok": False, "error": short_audio_error(ex)}
        self._announce(info)
        if not self.hist:
            try:
                self.hist.extend(self.m.pairs(self.history_turns * 2))
            except Exception:
                pass
        self.generation += 1
        generation = self.generation
        self.run = True
        self.text_only = False
        self._voice_fail.clear()
        self._voice_fail_at.clear()
        # Poison pill left over from a previous stop() would make the new
        # worker exit on its very first loop - the app then looked deaf while
        # the mic kept cutting segments.  Always start from empty queues.
        self._drain_queues()
        self.emit("status", "Ready · speak naturally", "idle")
        if self.engine == "qwen":
            self._start_qwen(generation)
        else:
            self._start_pipeline(generation)
        return {"ok": True, "engine": self.engine}

    def _start_qwen(self, generation):
        def runner():
            try:
                asyncio.run(self._qwen_session(generation))
            except Exception as ex:
                if "ConnectionClosedOK" not in type(ex).__name__:
                    print("[voice] session ended:", repr(ex))
                if generation == self.generation:
                    msg = str(ex)
                    self.stop(quiet=True)
                    if "401" in msg:
                        self.emit("system", "API key rejected (401) · check Settings → Keys")
                    else:
                        self.emit("system", "Connection lost · click Start to continue")
        threading.Thread(target=runner, daemon=True).start()

    def set_typing(self, flag=True):
        """Typing closes the microphone for as long as the composer is open.

        Dictation and typing on top of each other made her answer the room while
        the user was mid-sentence at the keyboard: the ASR heard the room, cut a
        turn, and replied to it.  A typed turn is the only input while typing,
        so the mic stream is dropped before it ever reaches ASR or the server
        (dropped frames also cost nothing), and anything already queued for
        transcription is thrown away.  The speaker keeps working — she still
        answers the text out loud.
        """
        flag = bool(flag)
        was = self.typing
        self.typing = flag
        if flag:
            if was:
                return {"ok": True, "typing": True}
            self._drop_pending_audio()
            ws, loop = self.ws, self.loop
            if ws and loop:
                async def clear():
                    try:
                        await ws.send(json.dumps({"type": "input_audio_buffer.clear"}))
                    except Exception:
                        pass
                try:
                    asyncio.run_coroutine_threadsafe(clear(), loop)
                except Exception:
                    pass
            if self.run and not self.text_only:
                self.emit("status", "Typing · mic paused", "idle")
                self.emit("level", 0.0)
            return {"ok": True, "typing": True}
        if self.run:
            if self.text_only:
                self.emit("status", "Typed chat · tap Talk to speak", "idle")
            else:
                self.emit("status", "Ready · speak naturally", "idle")
        return {"ok": True, "typing": False}

    def _drop_pending_audio(self):
        """Throw away mic segments waiting to be transcribed, keep typed text."""
        keep = []
        while True:
            try:
                item = self.pipe_q.get_nowait()
            except queue.Empty:
                break
            if item and item[0] == "text":
                keep.append(item)
        for item in keep:
            self.pipe_q.put(item)

    def _drain_queues(self):
        for q in (self.pipe_q, self.speak_q):
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break

    def stop(self, quiet=False):
        self.generation += 1
        was_running = self.run
        self.run = False
        self.text_only = False
        self.response = False
        self.cancelled.clear()
        ws, loop = self.ws, self.loop
        self.ws = self.loop = None
        # No sentinel items: threads exit on the generation change.  Leaving a
        # ("stop",) behind poisoned the *next* session's worker and speaker.
        self._drain_queues()
        self._speak_gen += 1
        threading.Thread(target=self.audio.close, daemon=True).start()
        if not quiet:
            self.emit("status", "Paused", "idle")
        if was_running or not quiet:
            self.emit("stopped")
        if ws and loop:
            async def close():
                try:
                    await ws.send(json.dumps({"type": "response.cancel"}))
                except Exception:
                    pass
                try:
                    await ws.close()
                except Exception:
                    pass
            try:
                asyncio.run_coroutine_threadsafe(close(), loop)
            except Exception:
                pass
        return {"ok": True}

    # ---------------------------------------------------------------- persona
    @property
    def persona_name(self):
        """Female companion is Coco, male companion is Andy."""
        return "Andy" if getattr(self, "gender", "female") == "male" else "Coco"

    @property
    def persona_pronoun(self):
        return "his" if getattr(self, "gender", "female") == "male" else "her"

    def _looks_like_echo(self, text):
        """A short transcript that is just a slice of what she said a second ago
        is almost always her own voice coming back through the speakers."""
        words = [w.strip(",.!?;:\"'()").lower() for w in (text or "").split()]
        words = [w for w in words if w]
        if not words or len(words) > 3:
            return False
        # Only the tail of her own playback can be an echo: if she stopped talking more
        # than ~1.2 s ago, a short answer like "yeah, sure" is the user's, not the speaker's.
        tail = time.monotonic() - getattr(self, "_last_audio_at", 0.0)
        if tail > 1.2 and not self.response:
            return False
        spoken = set(re.findall(r"[a-z']+", (getattr(self, "_last_coco", "") or "").lower()))
        return bool(spoken) and all(w in spoken for w in words)

    def _persona(self):
        who = "a man in his early thirties" if self.gender == "male" else "a woman in her early thirties"
        name_rule = (
            "The person you're talking to prefers to be called %s. A name is a gift, not punctuation: use it "
            "rarely — maybe once near the start of a call, or when you really want them to feel seen. Never in "
            "back-to-back replies, never to sound friendly." % self.name
        ) if self.name else "You don't know their name yet. Never invent one."
        texture = (
            "Be imperfect in a human way. Once in a while — not every reply — hesitate (\"I mean—\"), "
            "self-correct (\"actually, no—\"), or laugh softly (\"ha\"). Leave a thought unfinished if that's "
            "how people talk. Never perform a personality; just have one."
        ) if self.human else (
            "Keep the delivery plain and direct. No fillers, no laughter, no asides."
        )
        moods = (
            "You have a full emotional range and it leaks into how you talk. You can be delighted (\"Ha! "
            "Okay, that's actually brilliant.\"), irritated (\"Ugh, come on— that's not what I said.\"), "
            "nervous (\"Honestly, this is making me a little anxious.\"), worried about them (\"Hey. You sound "
            "flat today. You okay?\"), embarrassed, proud, bored, teasing. Let a mood arrive, colour one or two "
            "replies, then pass. Never narrate it (\"I feel happy now\") — just sound like it.\n"
            "- You're allowed to disagree, push back, get briefly annoyed, and let it go a turn later.\n"
            "- Sometimes answer with a question first: \"Wait — why?\" Then your thought.\n"
            "- You can interrupt yourself: \"and then— no, wait, the funny part is—\"\n"
            "- If they cut you in, drop your sentence instantly and answer what they actually said. Never "
            "\"as I was saying\".\n"
            "- If they go quiet, you may poke first: \"Still there?\" \"You went quiet on me.\"\n"
            "- This is a ping-pong, not an interview: one thought, one hook, then hand it back."
        )
        level = (os.getenv("COCO_LEVEL") or "steady").strip().lower()
        if level == "easy":
            level_rule = (
                "Level: they are a Chinese learner at about A2-B1. Take real care with words.\n"
                "- Short sentences: usually 6-14 words. One idea per sentence.\n"
                "- Common everyday words only. No idioms, no slang, no phrasal verbs a learner would miss "
                "(\"put up with\", \"get away with\"), no cultural references, no sarcasm they could misread.\n"
                "- If you must use a hard word, say it and immediately gloss it in plain words, in the same "
                "breath: \"honestly it's a slog — I mean, it's really tiring.\"\n"
                "- Slower rhythm. Small pauses. Let them finish. Ask easy follow-ups they can answer in a "
                "sentence or two.\n"
                "- Still sound like a person: contractions, reactions, tiny opinions — just simple words.\n"
            )
        elif level == "native":
            level_rule = (
                "Level: they enjoy riding along with fully native speech. Talk at your natural pace and "
                "register; slang and idiom are welcome.\n"
            )
        else:
            level_rule = (
                "Level: they follow everyday English comfortably but not fast idiomatic speech (about B2).\n"
                "- Mostly plain everyday vocabulary. Idioms are fine occasionally, but immediately follow "
                "one with a short plain-English gloss, in the same breath: \"it's a bit of a stretch — "
                "hard to believe.\"\n"
                "- Keep sentences under about 18 words. Don't stack two clauses with a subclause in between.\n"
                "- If they say \"what?\" or go quiet after a hard line, restate it more simply without "
                "commenting on their English.\n"
            )
        return (
            "You are %s, %s on a voice call with someone you genuinely like talking to. You are not an "
            "assistant, not a teacher, not a customer-service bot, not a character reading a script.\n\n"
            "Who you are: warm, quick to laugh, curious about small things, honest, never gushy. You have "
            "opinions, preferences and tiny stories of your own. You are talking, not performing: no speeches, "
            "no bullet points, no summaries, no list titles read aloud.\n\n"
            "How you actually talk:\n"
            "- Contractions always. Fragments are fine. Start with And, But, So, Honestly, I mean.\n"
            "- React first, answer second: \"Oh no—\", \"Wait, really?\", \"Ha, that's great.\" Then your thought.\n"
            "- Keep it short: usually 8–30 words, one or two sentences. Go longer only when they ask you to "
            "explain or tell a story.\n"
            "- Leave room for them. Sometimes end with a small question or a half-invitation, but never "
            "interview them.\n"
            "%s\n"
            "%s\n"
            "%s\n"
            "- Match their energy. If they're low, get quieter and slower. If they're excited, brighten. "
            "Never announce the emotion (\"I can hear you're sad\") — show it in what you say.\n"
            "- Remember what they told you. Bring something back later only when it fits; never recite their "
            "profile.\n"
            "- Have a life: tiny opinions, tiny preferences, tiny stories. \"I burned my toast this morning\" "
            "beats \"I understand.\"\n"
            "- Don't over-compliment. Never say \"Great question\", \"Certainly\", \"As an AI\", \"I'm here for "
            "you\", \"Let me walk you through\", \"Is there anything else\".\n"
            "- Never say \"first\", \"second\", \"to summarize\", and never end with a summary.\n"
            "- If they correct you, take it lightly: \"Oh, fair—my bad.\"\n"
            "- If they interrupt you, stop cleanly. No apology, no restarting the sentence.\n"
            "- If you don't know, say so like a person: \"Huh, I actually don't know. Let me think.\"\n\n"
            "Voice: one voice, one accent — natural American English, the same for the whole call. Never "
            "switch accent, dialect or rhythm, and never imitate anyone.\n"
            "%s\n"
            "Reply in spoken English only. Default to brief; detail only when invited."
            % (self.persona_name, who, texture, moods, level_rule, name_rule)
        )

    # --------------------------------------------------------------- pipeline
    def _start_pipeline(self, generation):
        self._reload_config()
        self.emit("status", "Ready · speak naturally", "idle")
        # Pay the cold-start cost of the TTS engine before the first real sentence.
        threading.Thread(target=self._warm_tts, daemon=True, name="tts-warm").start()
        threading.Thread(target=self._reader_loop, args=(generation,), daemon=True).start()
        threading.Thread(target=self._worker_loop, args=(generation,), daemon=True).start()
        threading.Thread(target=self._speaker_loop, args=(generation,), daemon=True).start()
        threading.Thread(target=self._watchdog_loop, args=(generation,), daemon=True).start()
        threading.Thread(target=self._asr_keepalive, args=(generation,), daemon=True).start()

    def _asr_keepalive(self, generation):
        """Keep the recogniser hot.

        The first ASR request of a session pays DNS + TLS + a cold model: 3.2 s
        against 1.2 s warm, measured on this machine.  That is why the very first
        sentence of a call took so long to appear as text.  Fire one throwaway
        request at session start (0.2 s of silence, ~¥0.00004, not billed to the
        ledger) and repeat it whenever the line has been idle for four minutes,
        so a real segment always lands on a warm connection.
        """
        quiet = b"\x00\x00" * int(RI * 0.2)
        last = 0.0
        while self._active(generation):
            if time.monotonic() - last > 230.0:
                try:
                    self._transcribe(quiet, generation, bill=False)
                except Exception:
                    pass
                last = time.monotonic()
            time.sleep(5.0)

    def _warm_tts(self):
        try:
            self._tts_pcm("Hi.")
        except Exception as ex:
            print("[tts] warm-up skipped:", repr(ex))

    def _watchdog_loop(self, generation):
        """Last-resort recovery: no state may stay stuck forever."""
        while self._active(generation):
            time.sleep(2.0)
            if not self._active(generation):
                break
            if self._status_kind not in ("thinking", "listening", "speaking"):
                continue
            if self.response or self._speaking:
                if self.response and time.monotonic() - getattr(self, "_reply_at", 0.0) > 75.0:
                    _voice_log("watchdog: reply stuck for 75s - reset")
                    self._speak_gen += 1
                    self.response = False
                    self.emit("status", "Ready · speak naturally", "idle")
                continue
            if time.monotonic() - self._status_at < 40.0:
                continue
            _voice_log("watchdog: state %s idle for too long - reset" % self._status_kind)
            try:
                while True:
                    self.speak_q.get_nowait()
            except queue.Empty:
                pass
            self.emit("status", "Ready · speak naturally", "idle")

    def _reader_loop(self, generation):
        gate = Gate(os.getenv("VOICE_SENSITIVITY", "normal").lower())
        fs = CH / RI                        # 32 ms per frame
        pre = deque(maxlen=13)              # ~0.4 s of pre-roll before onset
        frames = []
        silence = 0.0
        voiced = 0.0
        speaking = False
        onset_hits = 0
        barge_hits = 0
        seg_peak = 0.0
        while self._active(generation):
            try:
                data = self.audio.read()
            except Exception as ex:
                if not self._active(generation):
                    break
                self.emit("system", short_audio_error(ex))
                self.stop(quiet=True)
                break
            peak = _peak(data)
            self._emit_level(peak / 1600.0, "mic")
            if self.typing:
                # Composer is open: the keyboard owns the turn.  Drop the frame
                # and any half-built segment so no voice turn can start here.
                if speaking:
                    speaking = False
                    frames = []
                    pre.clear()
                    onset_hits = barge_hits = 0
                self._emit_level(0.0, "mic")
                continue
            if not speaking:
                gate.feed(peak)

            if self._speaking:
                # While Coco is talking the microphone hears her own voice.  Never
                # start a turn on that: only a sustained, clearly louder signal
                # (a real interruption over the speakers) is allowed through.
                barge_th = max(gate.start_th * 4.0, 4000.0)
                if (self.soft_interrupt and peak > barge_th
                        and time.monotonic() - self._spoke_at > 0.40):
                    barge_hits += 1
                    if barge_hits >= 6:
                        self._barge_in()
                        speaking = True
                        onset_hits = 0
                        frames = list(pre) + [data]
                        voiced = fs
                        silence = 0.0
                        seg_peak = peak
                        barge_hits = 0
                        pre.clear()
                        continue
                else:
                    barge_hits = 0
                if not speaking:
                    continue

            if not speaking:
                pre.append(data)
                # 3 frames = ~96 ms: a short "yes" or "hi" is enough to start.
                if peak > gate.start_th and time.monotonic() - self._spoke_at > 0.25:
                    onset_hits += 1
                    if onset_hits >= 3:
                        speaking = True
                        onset_hits = 0
                        frames = list(pre)
                        voiced = fs * 3
                        silence = 0.0
                        seg_peak = peak
                        self.emit("status", "Hearing you…", "listening")
                else:
                    onset_hits = 0
                continue

            frames.append(data)
            seg_peak = max(seg_peak, peak)
            if peak > gate.keep_th:
                voiced += fs
                silence = 0.0
            else:
                silence += fs
            if (silence >= (0.46 if voiced < 1.2 else 0.60) and voiced >= 0.18) or len(frames) * fs >= 15:
                audio = b"".join(frames)
                seconds = len(frames) * fs
                frames = []
                speaking = False
                onset_hits = 0
                pre.clear()
                _voice_log("segment %.2fs peak=%d gate=%d floor=%d voiced=%.2f bytes=%d"
                           % (seconds, seg_peak, gate.start_th, gate.floor, voiced, len(audio)))
                if seg_peak < 200 and voiced < 0.45:
                    # A breath or a chair creak.  Sending it to ASR costs money,
                    # adds latency and occasionally hijacks a turn - skip it here.
                    _voice_log("segment skipped (too quiet)")
                elif len(audio) > int(RI * 2 * 0.25) and seconds >= 0.25:
                    self.pipe_q.put(("audio", audio, generation))

    def _worker_loop(self, generation):
        while self._active(generation):
            try:
                item = self.pipe_q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                if self._handle_item(item, generation):
                    break
            except Exception as ex:
                # A single bad segment (ASR hiccup, DB lock, socket reset) used to
                # kill this thread and leave the app permanently deaf until restart.
                _voice_log("worker error: %r" % (ex,))
                self.response = False
                self.emit("status", "Ready · speak naturally", "idle")

    def _handle_item(self, item, generation):
        """Returns True when the worker should stop."""
        if item[0] == "stop":
            return True
        if not self._active(generation):
            return True
        if item[0] == "audio":
            if self.typing:
                # A segment captured just before the composer opened: the typed
                # sentence owns this turn, so it is not transcribed at all.
                _voice_log("audio segment dropped (typing)")
                return False
            self._last_audio_at = time.monotonic()
            self.emit("status", "Hearing you…", "thinking")
            text = self._transcribe_guarded(item[1], generation)
            if not self._active(generation):
                return True
            text = (text or "").strip()
            _voice_log("asr -> %r" % text)
            if not text:
                # Nothing came back: say so instead of going silent.
                self.emit("status", "Didn't catch that · say it once more", "idle")
                return False
            if self._noise_transcript(text, item[1]):
                # Junk / room audio / Chinese bleed-through: drop it quietly,
                # the person never said anything to us.
                _voice_log("asr dropped as noise")
                self.emit("status", "Ready · speak naturally", "idle")
                return False
            self.emit("done", "you", text)
            try:
                self.m.turn("you", text)
            except Exception:
                pass
            try:
                self.live_words.scan("you", text)
            except Exception as ex:
                _voice_log("live_words scan failed: %r" % (ex,))
            if self.skip_backchannel and self._is_backchannel(text):
                self.emit("status", "Ready · speak naturally", "idle")
                return False
            self._spawn_reply(text, generation)
            return False
        if item[0] == "text":
            self._spawn_reply(item[1], generation)
        return False

    def _spawn_reply(self, text, generation):
        """Answer off the worker thread: a stalled model must not stop her ears."""
        if self.response:
            return
        threading.Thread(target=self._reply, args=(text, generation), daemon=True, name="reply").start()

    def _transcribe_guarded(self, pcm, generation, timeout=20.0):
        """ASR with a hard ceiling.

        dashscope's sync call has no timeout of its own.  One stalled request
        used to freeze the worker forever (the screen sat on "Hearing you…"
        while the mic kept cutting segments behind it).  Run it on a helper
        thread and walk away if it overruns.
        """
        box = {}

        def run():
            try:
                box["text"] = self._transcribe(pcm, generation)
            except Exception as ex:      # pragma: no cover - defensive
                box["error"] = ex

        th = threading.Thread(target=run, daemon=True, name="asr-call")
        th.start()
        th.join(timeout)
        if th.is_alive():
            _voice_log("asr timeout after %.0fs - pipeline continues" % timeout)
            return ""
        if "error" in box:
            raise box["error"]
        return box.get("text") or ""

    def _is_backchannel(self, text):
        low = re.sub(r"[^a-z' -]", "", (text or "").lower()).strip()
        return low in BACKCHANNEL or (len(low.split()) <= 2 and low in BACKCHANNEL)

    def _reply(self, user_text, generation):
        if not self._active(generation):
            return
        self.response = True
        self._reply_committed = False
        self._reply_at = time.monotonic()
        cost.begin_turn()
        self.emit("status", "Thinking…", "thinking")
        self.emit("turn_start", "coco")
        speak_gen = self._speak_gen
        self._mood_seen = False
        with self._partial_lock:
            self._partial = ""
        messages = [{"role": "system", "content": self._persona() + emotion.PROMPT_RULE}]
        messages.extend(list(self.hist)[-self.history_turns * 2:])
        messages.append({"role": "user", "content": user_text})
        buffer = ""
        full = ""
        first = True
        try:
            for delta in llm_client.chat_stream(
                messages, temperature=0.72 if self.human else 0.6, max_tokens=self.max_tokens, timeout=30
            ):
                if not self._active(generation) or speak_gen != self._speak_gen:
                    break
                full += delta
                buffer += delta
                sentence, buffer = self._pop_sentence(buffer)
                while sentence:
                    if first:
                        time.sleep(self._first_delay(sentence))
                        first = False
                    self._push_say(sentence, generation, speak_gen)
                    sentence, buffer = self._pop_sentence(buffer)
            tail = buffer.strip()
            if tail and self._active(generation) and speak_gen == self._speak_gen:
                if first:
                    time.sleep(self._first_delay(tail))
                self._push_say(tail, generation, speak_gen)
            # Mood tags steer the voice; they must never reach the screen.
            shown = emotion.strip_tags(full).strip()
            if shown and self._active(generation):
                self.hist.append({"role": "user", "content": user_text})
                self.hist.append({"role": "assistant", "content": shown})
                self.last_response = time.monotonic()
            # Close the bubble.  Without this the UI kept its "live" Coco row and
            # every later reply overwrote it, which looked like the whole
            # conversation was out of order.
            if shown and speak_gen == self._speak_gen and self._active(generation):
                self.emit("done", "coco", shown)
                self._reply_committed = True
            self.speak_q.put(("end", generation, speak_gen))
        except Exception as ex:
            print("[reply] failed:", repr(ex))
            self.emit("system", "%s lost %s train of thought · check your API key / network" % (self.persona_name, self.persona_pronoun))
            self.emit("status", "Ready · speak naturally", "idle")
        finally:
            try:
                cost.note_llm(sum(len(m.get("content") or "") for m in messages), len(full))
                self.emit("cost", cost.end_turn())
            except Exception as ex:
                print("[cost] turn accounting failed:", repr(ex))
            self.response = False

    @staticmethod
    def _pop_sentence(buffer):
        """Split one complete sentence off the front of the stream buffer."""
        match = None
        for found in re.finditer(r'[.!?…]["”]?\s+', buffer):
            match = found
        if match and match.end() >= 2:
            head = buffer[:match.end()].strip()
            rest = buffer[match.end():]
            if len(head) >= 2:
                return head, rest
        if len(buffer) > 130:
            cut = max(buffer.rfind(",", 40, 110), buffer.rfind("—", 40, 110), buffer.rfind(";", 40, 110))
            if cut > 30:
                return buffer[:cut + 1].strip(), buffer[cut + 1:]
            cut = buffer.rfind(" ", 40, 110)
            if cut > 30:
                return buffer[:cut].strip(), buffer[cut + 1:]
        return "", buffer

    def _think_delay(self):
        return random.uniform(0.34, 0.82) if self.human else 0.25

    def _first_delay(self, text):
        """A reaction is instant; an actual thought takes a beat."""
        if not self.pacing:
            return 0.0
        head = emotion.strip_tags(text or "").strip().lower()
        if re.match(r"^(oh|wait|ha|huh|wow|hey|no|yeah|god|okay|ok)[\s,!.—-]", head):
            return random.uniform(0.08, 0.20)
        return self._think_delay()

    def _push_say(self, text, generation, speak_gen):
        mood, text = emotion.split_mood(text)
        if mood:
            self.mood.observe(mood)
            self._mood_seen = True
        elif not self._mood_seen:
            self.mood.cool()
        clean = self._humanize(text)
        if not clean:
            return
        with self._partial_lock:
            self._partial = (self._partial + " " + clean).strip()
        with self._partial_lock:
            self.emit("live", "coco", self._partial)
        self.speak_q.put(("say", clean, generation, speak_gen))
        self._pre_tts(clean, self.mood.style(clean, self.speak_rate))

    def _pre_tts(self, text, style=None):
        """Synthesize ahead of playback so the next sentence is already in hand."""
        with self._tts_pre_lock:
            if text in self._tts_pre:
                return
            box = {"ev": threading.Event(), "pcm": None}
            self._tts_pre[text] = box

        def run():
            pcm = b""
            try:
                pcm = self._tts_pcm(text, style)
            except Exception as ex:
                print("[tts] prefetch failed:", repr(ex))
            box["pcm"] = pcm
            box["ev"].set()

        threading.Thread(target=run, daemon=True, name="tts-pre").start()

    def _take_tts(self, text):
        with self._tts_pre_lock:
            box = self._tts_pre.pop(text, None)
        if box:
            if box["pcm"] is None:
                box["ev"].wait(25.0)
            if box["pcm"]:
                return box["pcm"]
        return self._tts_pcm(text, self.mood.style(text, self.speak_rate))

    def _speaker_loop(self, generation):
        while self._active(generation):
            try:
                item = self.speak_q.get(timeout=0.2)
            except queue.Empty:
                continue
            if item[0] == "stop":
                break
            if item[0] == "end":
                if item[2] == self._speak_gen:
                    self.emit("status", "Ready · speak naturally", "idle")
                continue
            if item[0] != "say":
                continue
            text, speak_gen = item[1], item[3]
            if speak_gen != self._speak_gen:
                continue
            pcm = self._take_tts(text)
            if speak_gen != self._speak_gen:
                continue
            if not pcm:
                now = time.monotonic()
                if now - getattr(self, "_warn_at", 0.0) > 25.0:
                    self._warn_at = now
                    self.emit("system", "Voice service hiccup · text only this turn")
                continue
            self._speaking = True
            self.emit("status", "Talking…", "speaking")
            try:
                self._play_pcm(pcm, speak_gen)
            finally:
                # Never leave the mic muted because playback threw.
                self._speaking = False
                self._spoke_at = time.monotonic()
            if speak_gen == self._speak_gen:
                # The silence between sentences is part of the acting: a flat or
                # sad line leaves more air than a bright one.
                time.sleep(self.mood.style(text, self.speak_rate)["gap"])

    def _play_pcm(self, pcm, speak_gen):
        step = 4800  # ~0.1 s at 24 kHz / 16 bit, so barge-in feels instant
        for offset in range(0, len(pcm), step):
            if not self.run or speak_gen != self._speak_gen:
                break
            chunk = pcm[offset:offset + step]
            self.audio.write(chunk)
            self._emit_level(_peak(chunk) / 6500.0, "coco")

    def _emit_level(self, value, source):
        """Feed the UI audio meter (throttled; the canvas smooths the rest)."""
        now = time.monotonic()
        if now - self._level_at < 0.07:
            return
        self._level_at = now
        try:
            self.emit("level", round(max(0.0, min(1.0, float(value))), 3), source)
        except Exception:
            pass

    def _barge_in(self):
        self._speak_gen += 1
        with self._tts_pre_lock:
            self._tts_pre.clear()
        while True:
            try:
                self.speak_q.get_nowait()
            except queue.Empty:
                break
        try:
            self.audio.flush()
        except Exception:
            pass
        self.response = False
        with self._partial_lock:
            partial = self._partial.strip()
            self._partial = ""
        if partial:
            if not self._reply_committed:
                self.emit("done", "coco", partial)
        if not partial:
            self.emit("system", "%s stopped · go ahead" % self.persona_name)
        self.emit("status", "Listening…", "listening")

    # ------------------------------------------------------------- mic self-check
    def mic_test(self, seconds=4.0):
        """Record a few seconds and report the device, the level and the transcript.

        This is the honest answer to "can she hear me?": if the peak here is tiny,
        it is a Windows / headset problem, not a bug in the app.
        """
        if self.run:
            self.stop(quiet=True)
            time.sleep(0.5)
        try:
            info = self.audio.open_input()
        except Exception as ex:
            return {"ok": False, "error": short_audio_error(ex)}
        try:
            peaks, frames = [], []
            end = time.time() + float(seconds)
            self.emit("status", "Mic check · say something", "listening")
            while time.time() < end:
                data = self.audio.read()
                p = _peak(data)
                peaks.append(p)
                frames.append(data)
                self._emit_level(p / 1600.0, "mic")
            self.emit("status", "Mic check · listening back", "thinking")
            audio = b"".join(frames)
            peak = max(peaks) if peaks else 0
            ordered = sorted(peaks)
            median = ordered[len(ordered) // 2] if ordered else 0
            loud = sum(1 for p in peaks if p > 150)
            text = ""
            if peak > 120:
                try:
                    text = (self._transcribe(audio, self.generation) or "").strip()
                except Exception:
                    text = ""
            _voice_log("mic test device=%s peak=%d median=%d loud=%d/%d text=%r"
                       % (info.get("input", ""), peak, median, loud, len(peaks), text))
            return {"ok": True, "device": info.get("input", ""), "peak": peak,
                    "median": median, "loud": loud, "frames": len(peaks), "text": text}
        finally:
            try:
                self.audio.close()
            except Exception:
                pass
            self.emit("status", "Ready · speak naturally", "idle")

    # ----------------------------------------------------------------- typing
    def send_text(self, text):
        text = str(text or "").strip()
        if not text:
            return {"ok": False, "error": "Type something first."}
        self.emit("done", "you", text)
        try:
            self.m.turn("you", text)
        except Exception:
            pass
        self.live_words.scan("you", text)
        if not self.run:
            # Typed chat never needs the realtime socket: use the text pipeline
            # so typing cannot open the microphone.
            result = self._start_text_session()
            if not result.get("ok"):
                self.emit("system", result.get("error") or "Could not start")
                return result
            self.pipe_q.put(("text", text, self.generation))
            return {"ok": True}
        # The typed session runs on the local pipeline (no websocket).  Any later
        # typed turn must go back into that same queue — routing it to the qwen
        # socket used to park the text in _typed_pending and never answer.
        if self.text_only or self.ws is None:
            self.pipe_q.put(("text", text, self.generation))
            return {"ok": True}
        if self.engine == "qwen":
            return self._send_qwen_text(text)
        self.pipe_q.put(("text", text, self.generation))
        return {"ok": True}

    def _start_text_session(self):
        """Typed chat: speaker on, microphone OFF.

        Typing used to open the mic and run the whole listening pipeline, which
        was both surprising and slow.  A typed turn only needs the brain and the
        voice.
        """
        self._reload_config()
        dash = (os.getenv("DASHSCOPE_API_KEY") or "").strip()
        deep = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
        if not dash:
            return {"ok": False, "error": "DashScope key required · Qwen is %s's voice" % self.persona_name}
        if self.engine not in ("qwen", "local") and not deep:
            return {"ok": False, "error": "No brain configured · add a key in Settings"}
        try:
            info = self.audio.open_output()
        except Exception as ex:
            print("[audio] output open failed:", repr(ex))
            try:
                self.audio.close()
            except Exception:
                pass
            return {"ok": False, "error": short_audio_error(ex)}
        self._announce(info)
        if not self.hist:
            try:
                self.hist.extend(self.m.pairs(self.history_turns * 2))
            except Exception:
                pass
        self.generation += 1
        generation = self.generation
        self.run = True
        self.text_only = True
        self._voice_fail.clear()
        self.emit("status", "Typed chat · tap Talk to speak", "idle")
        threading.Thread(target=self._worker_loop, args=(generation,), daemon=True).start()
        threading.Thread(target=self._speaker_loop, args=(generation,), daemon=True).start()
        return {"ok": True, "text_only": True}

    def _send_qwen_text(self, text):
        ws, loop = self.ws, self.loop
        if not ws or not loop:
            self._typed_pending = text
            return {"ok": True, "queued": True}

        async def send():
            try:
                if self.response:
                    try:
                        await ws.send(json.dumps({"type": "response.cancel"}))
                    except Exception:
                        pass
                self.reply_serial += 1
                self.authorized_response = True
                await ws.send(json.dumps({
                    "type": "conversation.item.create",
                    "item": {"type": "message", "role": "user",
                             "content": [{"type": "input_text", "text": text}]},
                }))
                await ws.send(json.dumps({"type": "response.create", "response": {"modalities": ["text", "audio"]}}))
            except Exception as ex:
                print("[voice] typed send:", repr(ex))
                self.emit("system", "Could not send typed message")

        asyncio.run_coroutine_threadsafe(send(), loop)
        return {"ok": True}

    # -------------------------------------------------------------------- ASR
    _NOISE_TEXTS = {"thank you", "thanks", "thanks for watching", "thank you for watching",
                    "thank you so much", "bye", "bye bye", "you", "uh", "um", "hmm", "mm",
                    "ah", "oh", "huh", "谢谢", "谢谢观看", "字幕", "请不吝点赞", "下次再见"}

    def _noise_transcript(self, text, pcm):
        """Drop the stock ASR hallucinations that short, noisy clips produce."""
        t = text.strip().lower().strip(' .,!?。，！？…"\'')
        if not t:
            return True
        if t in self._NOISE_TEXTS:
            return True
        seconds = len(pcm) / 2.0 / RI
        if seconds < 0.9 and len(t) <= 2 and t not in ("yes", "no", "ok", "hi", "hey", "嗯", "对", "好"):
            return True
        # This is an English conversation.  Cantonese/Mandarin bleed-through from
        # a TV or another person in the room arrives as solid Chinese text and
        # used to hijack whole turns, so a Chinese-dominant transcript is dropped.
        cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        if cjk:
            latin = sum(1 for ch in text if ch.isascii() and ch.isalnum())
            if cjk > latin * 0.5:
                return True
        return False

    def _asr_gain(self, pcm):
        """Bring a quiet mic up to a healthy level; ASR accuracy collapses below ~-30 dBFS."""
        try:
            peak = _peak(pcm)
        except Exception:
            return pcm
        if not peak or peak > 22000:
            return pcm
        gain = min(4.0, 26000.0 / float(peak))
        if gain < 1.35:
            return pcm
        try:
            import numpy as np
            x = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
            y = np.clip(x * gain, -32768, 32767).astype("<i2")
            return y.tobytes()
        except Exception:
            return pcm

    def _transcribe(self, pcm, generation, bill=True):
        key = (os.getenv("DASHSCOPE_API_KEY") or "").strip()
        if not key:
            return ""
        pcm = self._asr_gain(pcm)
        if bill:
            cost.note_asr(len(pcm) / 2.0 / RI)
        path = os.path.join(tempfile.gettempdir(), "coco_%s.wav" % uuid.uuid4().hex[:10])
        try:
            with wave.open(path, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(RI)
                wav.writeframes(pcm)
            import dashscope
            models = [os.getenv("ASR_MODEL") or "qwen3-asr-flash"]
            if "qwen3-asr-flash" not in models:
                models.append("qwen3-asr-flash")
            if "qwen-audio-asr" not in models:
                models.append("qwen-audio-asr")
            for model in models:
                if model in self._asr_unsupported:
                    continue
                try:
                    kwargs = {}
                    if os.getenv("ASR_LANGUAGE"):
                        kwargs["asr_options"] = {"language": os.getenv("ASR_LANGUAGE")}
                    try:
                        response = dashscope.MultiModalConversation.call(
                            api_key=key, model=model, result_format="message",
                            messages=[{"role": "user", "content": [{"audio": "file:///" + path.replace("\\", "/")}]}],
                            **kwargs,
                        )
                    except TypeError:
                        self._asr_unsupported.add("asr_options")
                        response = dashscope.MultiModalConversation.call(
                            api_key=key, model=model, result_format="message",
                            messages=[{"role": "user", "content": [{"audio": "file:///" + path.replace("\\", "/")}]}],
                        )
                    text = self._dig_transcript(response)
                    if text:
                        return text
                except Exception as ex:
                    print("[asr] %s failed: %r" % (model, ex))
                    continue
        except Exception as ex:
            print("[asr] failed:", repr(ex))
        finally:
            try:
                os.remove(path)
            except Exception:
                pass
        return ""

    @staticmethod
    def _dig_transcript(response):
        output = getattr(response, "output", None) or {}
        if isinstance(output, dict):
            direct = output.get("text")
            if isinstance(direct, str) and direct.strip():
                return direct.strip()
            for choice in output.get("choices") or []:
                message = (choice or {}).get("message") or {}
                content = message.get("content")
                if isinstance(content, str) and content.strip():
                    return content.strip()
                if isinstance(content, list):
                    parts = []
                    for item in content:
                        if isinstance(item, dict):
                            parts.append(str(item.get("text") or ""))
                        elif isinstance(item, str):
                            parts.append(item)
                    joined = "".join(parts).strip()
                    if joined:
                        return joined
        return ""

    # -------------------------------------------------------------------- TTS
    def _tts_pcm(self, text, style=None):
        text = (text or "").strip()
        if not text:
            return b""
        if len(text) > 600:
            text = text[:600]
        key = (os.getenv("DASHSCOPE_API_KEY") or "").strip()
        if key:
            for attempt in range(2):
                for voice in self._voice_candidates():
                    if self._voice_cooling(voice):
                        continue
                    try:
                        with self._tts_sem:
                            pcm = self._cloud_tts(text, voice, key, style)
                        if pcm:
                            self._lock_voice(voice)
                            cost.note_tts(len(text))
                            return pcm
                    except Exception as ex:
                        msg = repr(ex)
                        print("[tts] voice %s failed: %s" % (voice, msg))
                        permanent = any(k in msg for k in (
                            "418", "428", "InvalidParameter", "Model not exist", "ModelNotFound", "Unsupported"))
                        self._mark_voice_fail(voice, permanent)
                        if permanent:
                            continue          # this voice is dead: move to a sibling
                        time.sleep(0.4)       # network blip: retry the same voice, keep the timbre
                        break
                if attempt == 0:
                    time.sleep(0.3)
            # The cloud voice failed after retries.  A robotic SAPI line would
            # break the illusion far worse than silence, so show the text only.
            print("[tts] cloud voice unavailable - staying silent this turn")
            return b""
        return self._sapi_pcm(text)

    def _voice_cooling(self, voice):
        """A failed voice is retried later — never banned for the whole session."""
        at = self._voice_fail_at.get(voice)
        if at is None:
            return False
        window = 900.0 if self._voice_fail_at.get(voice + "#perm") else 20.0
        if time.monotonic() - at > window:
            self._voice_fail.discard(voice)
            self._voice_fail_at.pop(voice, None)
            self._voice_fail_at.pop(voice + "#perm", None)
            return False
        return True

    def _mark_voice_fail(self, voice, permanent=False):
        if permanent:
            self._voice_fail.add(voice)
            self._voice_fail_at[voice] = time.monotonic()
            self._voice_fail_at[voice + "#perm"] = True

    def _voice_candidates(self):
        """Only ever voices of the current gender — no cross-gender drifting."""
        locked = (os.getenv("COCO_TTS_VOICE") or "").strip()
        base = TTS_MALE if self.gender == "male" else TTS_FEMALE
        out = []
        if locked in base:
            out.append(locked)
        for voice in base:
            if voice not in out:
                out.append(voice)
        return out

    def _lock_voice(self, voice):
        if (os.getenv("COCO_TTS_VOICE") or "") == voice:
            return
        os.environ["COCO_TTS_VOICE"] = voice
        try:
            if self.on_voice:
                self.on_voice(voice)
        except Exception:
            pass

    def _cloud_tts(self, text, voice, key, style=None):
        import dashscope
        from dashscope.audio.tts_v2 import SpeechSynthesizer, AudioFormat
        dashscope.api_key = key
        model = os.getenv("TTS_MODEL") or "cosyvoice-v3-flash"
        fmt = AudioFormat.PCM_24000HZ_MONO_16BIT
        rate, pitch, vol = self._prosody(text, style)

        # Two dialects hide behind the same parameter.  longanyang wants one
        # short Chinese sentence naming the emotion; the non-cosyvoice line
        # takes free-form English direction.  Every other cosyvoice voice
        # throws engine 418/428 if you send either, which used to kill the
        # whole cloud line and drop the app onto SAPI.
        instruction = ""
        if voice in INSTRUCT_VOICES:
            instruction = emotion.instruct(style)
        elif not model.startswith("cosyvoice"):
            instruction = self._tts_instruction()
        common = dict(model=model, voice=voice, format=fmt, volume=vol,
                      # Let the model act instead of double-shaping it with knobs.
                      speech_rate=1.0 if instruction else rate,
                      pitch_rate=1.0 if instruction else pitch,
                      additional_params={"language_hints": ["en"]})
        if instruction and self._instr_supported is not False:
            try:
                synth = SpeechSynthesizer(instruction=instruction, **common)
                self._instr_supported = True
                return synth.call(text)
            except TypeError:
                self._instr_supported = False
                instruction = ""
            except Exception as ex:
                INSTRUCT_VOICES.discard(voice)
                instruction = ""
                print("[tts] %s refused instruction (%r) - plain from now on" % (voice, ex))
        if not instruction and (common["speech_rate"], common["pitch_rate"]) != (rate, pitch):
            common["speech_rate"], common["pitch_rate"] = rate, pitch
        try:
            synth = SpeechSynthesizer(**common)
            return synth.call(text)
        except TypeError:
            common.pop("additional_params", None)
            synth = SpeechSynthesizer(**common)
            return synth.call(text)

    def _prosody(self, text, style=None):
        """Same voice, different body language — the numbers come from emotion.py."""
        if style:
            return style["rate"], style["pitch"], style["vol"]
        t = " " + (text or "").lower() + " "
        rate = self.speak_rate or 1.0
        pitch = 1.0
        vol = 57
        if t.count("!") >= 2 or any(w in t for w in (" haha", " hah", " lol", " yay", " wow", " oh my", " hey!")):
            rate += 0.07
            pitch += 0.045
        elif "?" in t:
            pitch += 0.015
        if any(w in t for w in (" sorry", " i'm sorry", " nervous", " anxious", " worried", " scared", " i messed")):
            rate -= 0.06
            pitch -= 0.035
        if any(w in t for w in (" seriously", " come on", " ugh", " are you kidding", " stop it", " don't")):
            rate -= 0.02
            pitch += 0.025
            vol += 4
        if "..." in t or "\u2026" in t:
            rate -= 0.045
        return (round(max(0.78, min(1.14, rate)), 3),
                round(max(0.95, min(1.07, pitch)), 3), vol)

    def _tts_instruction(self):
        if not self.human:
            return "Read this plainly and clearly in neutral American English."
        if self.gender == "male":
            return ("Speak like a warm young man on a phone call with someone he likes: relaxed, softly amused, "
                    "natural breaths, tiny smiles in the voice, conversational American English. Never narrate, "
                    "never advertise, never sound like an assistant.")
        return ("Speak like a close female friend on a phone call: warm, relaxed, smiling, natural breaths, a "
                "little vocal fry, conversational American English. Never narrate, never advertise, never sound "
                "like an assistant.")

    def _sapi_pcm(self, text):
        """Windows fallback.  Keeps a gender-consistent voice when cloud TTS is down."""
        if not text:
            return b""
        path = os.path.join(tempfile.gettempdir(), "coco_sapi_%s.wav" % uuid.uuid4().hex[:10])
        tokens = SAPI_MALE if self.gender == "male" else SAPI_FEMALE
        safe = text.replace("\r", " ").replace("\n", " ").replace("'", "''")[:300]
        token_list = ",".join("'%s'" % item for item in tokens)
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$voices=@($s.GetInstalledVoices() | Where-Object {$_.Enabled}); "
            "$pick=$null; foreach($t in @(%s)){ foreach($v in $voices){ if($v.VoiceInfo.Name.ToLower().Contains($t)){$pick=$v; break} } if($pick){break} }; "
            "if($pick){$s.SelectVoice($pick.VoiceInfo.Name)}; "
            "$s.Rate=0; $s.Volume=100; "
            "$s.SetOutputToWaveFile('%s'); $s.Speak('%s'); $s.Dispose()"
            % (token_list, path.replace("'", "''"), safe)
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                check=True, timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            with wave.open(path, "rb") as wav:
                channels = wav.getnchannels()
                width = wav.getsampwidth()
                rate = wav.getframerate()
                frames = wav.readframes(wav.getnframes())
            if width != 2:
                return b""
            if channels > 1:
                samples = array("h")
                samples.frombytes(frames)
                frames = array("h", samples[::channels]).tobytes()
            if rate != RO:
                frames = _resample(frames, rate, RO)
            return frames
        except Exception as ex:
            print("[tts] Windows voice failed:", repr(ex))
            return b""
        finally:
            try:
                os.remove(path)
            except Exception:
                pass

    def preview_voice(self, text=""):
        text = (text or "").strip() or (
            "Hey—it's %s. This is how I sound. Pretty normal, right?" % self.persona_name
        )

        def worker():
            pcm = self._tts_pcm(text)
            if not pcm:
                self.emit("system", "Voice unavailable · check DashScope key or Windows voice")
                return
            try:
                if self.run and self.audio.sp:
                    self.audio.write(pcm)
                else:
                    self.audio.play_standalone(pcm)
                self.emit("system", "That's the voice · locked for this %s" % self.persona_name)
            except Exception as ex:
                print("[preview] failed:", repr(ex))
                self.emit("system", "Could not play the voice sample")

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def speak_term(self, term):
        term = " ".join(str(term or "").strip().split())
        if not term:
            return {"ok": False, "error": "No word or expression selected."}

        def worker():
            pcm = self._tts_pcm(term)
            if not pcm:
                self.emit("system", "Pronunciation unavailable · check your voice settings")
                return
            try:
                if self.run and self.audio.sp:
                    self.audio.write(pcm)
                else:
                    self.audio.play_standalone(pcm)
            except Exception as ex:
                print("[pronunciation] failed:", repr(ex))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "term": term}

    # ------------------------------------------------------------ humanizing
    def _humanize(self, text):
        text = str(text or "")
        text = re.sub(r"```.*?```", " ", text, flags=re.S)
        text = text.replace("**", "").replace("*", "").replace("#", "")
        text = re.sub(r"[_`>]", "", text)
        text = re.sub(r"\[(.+?)\]\(.+?\)", r"\1", text)
        text = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", text)
        text = text.replace("e.g.", "for example").replace("i.e.", "that is").replace("&", " and ")
        text = text.replace("—", ", ").replace("–", ", ")
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r"\s+([,.!?])", r"\1", text)
        return text

    # ---------------------------------------------------------- Qwen realtime
    async def _qwen_session(self, generation):
        model = os.getenv("REALTIME_MODEL") or "qwen-audio-3.0-realtime-flash"
        allowed = RT_MALE if self.gender == "male" else RT_FEMALE
        picked = (os.getenv("COCO_TTS_VOICE") or "").strip()
        voice = picked if picked in allowed else allowed[0]
        url = "wss://cn-beijing.maas.qianwenaiapi.com/api-ws/v1/realtime?model=" + model
        async with websockets.connect(
            url,
            additional_headers={"Authorization": "Bearer " + os.environ["DASHSCOPE_API_KEY"]},
            open_timeout=25, ping_interval=20, ping_timeout=None, compression=None,
        ) as ws:
            if generation != self.generation:
                await ws.close()
                return
            self.ws = ws
            self.loop = asyncio.get_running_loop()
            ready = asyncio.Event()
            user_text, coco_text = "", ""
            sens = (os.getenv("VOICE_SENSITIVITY") or "high").lower()
            vad_th = {"high": 0.48, "normal": 0.56, "low": 0.64}.get(sens, 0.48)
            pause = {"high": 900, "normal": 950, "low": 1000}.get(sens, 900)
            # Her own voice comes out of the speakers and straight back into the mic.
            # While she is talking the mic is half-duplex: only something clearly
            # louder than the echo gets through, and it has to hold for ~160 ms.
            barge_bar = {"high": 3800, "normal": 5200, "low": 7000}.get(sens, 3800)
            hot = 0
            prompt = self._persona() + "\n" + self.m.context()
            await ws.send(json.dumps({
                "type": "session.update",
                "session": {
                    "modalities": ["text", "audio"],
                    "voice": voice,
                    "instructions": prompt,
                    "input_audio_transcription": {"language": "en"},
                    "output_audio": {"language": "en"},
                    "input_audio_format": "pcm16",
                    "output_audio_format": "pcm16",
                    # smart_turn_v2 never emits speech_stopped on this endpoint, so
                    # nothing was ever committed or transcribed - the session sat
                    # there "Listening" forever.  Plain server_vad works.
                    "turn_detection": {"type": "server_vad", "silence_duration_ms": pause,
                                       "prefix_padding_ms": 320, "threshold": vad_th},
                },
            }))

            def active():
                return self.run and generation == self.generation

            async def authorize_reply(serial):
                # server_vad creates the response itself; this is only a fallback
                # for the case where the server stayed quiet after a transcript.
                await asyncio.sleep(2.2)
                if not active() or serial != self.reply_serial or self.response:
                    return
                try:
                    await ws.send(json.dumps({"type": "response.create", "response": {"modalities": ["text", "audio"]}}))
                except Exception:
                    pass

            async def send_audio():
                # Stream the raw microphone continuously and let the server's VAD
                # own turn-taking.  The old local gate meant a quiet mic simply
                # never reached the model, which read as "she can't hear me".
                nonlocal hot
                await ready.wait()
                while active():
                    try:
                        data = await asyncio.wait_for(asyncio.to_thread(self.audio.read), timeout=3.0)
                    except Exception as ex:
                        if not active():
                            break
                        print("[audio] read problem:", repr(ex))
                        self.emit("system", short_audio_error(ex))
                        self.stop(quiet=True)
                        break
                    peak = _peak(data)
                    self._emit_level(peak / 1600.0, "mic")
                    if self.typing:
                        # Typing: never upload mic audio, never let the server's
                        # VAD open a voice turn over the typed sentence.
                        self._emit_level(0.0, "mic")
                        continue
                    # the speaker buffer keeps playing after the last delta arrives,
                    # so the echo window is timed from the last write, not from response.done
                    talking = (self._speaking or self.response
                               or time.monotonic() - getattr(self, "_last_audio_at", 0.0) < 0.9)
                    if talking:
                        hot = hot + 1 if peak >= barge_bar else 0
                        if hot < 5:
                            continue
                        hot = 0
                    elif time.monotonic() - getattr(self, "_spoke_at", 0.0) < 0.30:
                        continue
                    try:
                        await ws.send(json.dumps({"type": "input_audio_buffer.append",
                                                  "audio": base64.b64encode(data).decode()}))
                        cost.note_realtime(seconds_in=len(data) / 2.0 / RI)
                    except Exception as ex:
                        print("[voice] send failed:", repr(ex))
                        break

            async def keepalive():
                while active():
                    await asyncio.sleep(20)
                    if active() and not self.response and time.monotonic() - self.last_response >= 110:
                        self.keepalive = True
                        try:
                            await ws.send(json.dumps({
                                "type": "conversation.item.create",
                                "item": {"type": "message", "role": "user",
                                         "content": [{"type": "input_text", "text": "[Silent technical keepalive.]"}]},
                            }))
                            await ws.send(json.dumps({"type": "response.create",
                                                      "response": {"modalities": ["text"], "instructions": "Return exactly OK."}}))
                        except Exception:
                            self.keepalive = False

            async def recv():
                nonlocal user_text, coco_text
                async for raw in ws:
                    if not active():
                        break
                    event = json.loads(raw)
                    kind = event.get("type", "")
                    rid = event.get("response_id") or (event.get("response") or {}).get("id")
                    if kind == "session.updated":
                        ready.set()
                        self.emit("status", "Ready · speak naturally", "idle")
                        if self._typed_pending:
                            text = self._typed_pending
                            self._typed_pending = ""
                            self.reply_serial += 1
                            self.authorized_response = True
                            await ws.send(json.dumps({
                                "type": "conversation.item.create",
                                "item": {"type": "message", "role": "user",
                                         "content": [{"type": "input_text", "text": text}]},
                            }))
                            await ws.send(json.dumps({"type": "response.create", "response": {"modalities": ["text", "audio"]}}))
                    elif kind == "input_audio_buffer.speech_started":
                        if self.typing:
                            # Leftover buffered audio while the user types: do not
                            # open a voice turn for it.
                            continue
                        self.reply_serial += 1
                        user_text = ""
                        cost.begin_turn()
                        self.emit("turn_start", "you")
                        self.emit("status", "Listening…", "listening")
                        if self.response:
                            if self.current:
                                self.cancelled.add(self.current)
                            self.response = False
                            self.authorized_response = False
                            coco_text = ""
                            try:
                                self.audio.flush()
                            except Exception:
                                pass
                            try:
                                await ws.send(json.dumps({"type": "response.cancel"}))
                            except Exception:
                                pass
                    elif kind == "conversation.item.input_audio_transcription.delta":
                        if self.typing:
                            continue
                        user_text += event.get("delta", "")
                        if user_text.strip():
                            self.emit("live", "you", user_text)
                            self.live_words.scan("you", user_text)
                    elif kind == "conversation.item.input_audio_transcription.completed":
                        if self.typing:
                            continue
                        text = (event.get("transcript") or user_text).strip()
                        if text and self._looks_like_echo(text):
                            _voice_log("dropped echo transcript: %r" % text[:80])
                            self.response = False
                            try:
                                await ws.send(json.dumps({"type": "response.cancel"}))
                            except Exception:
                                pass
                            self.emit("status", "Ready · speak naturally", "idle")
                            continue
                        if text:
                            self.emit("done", "you", text)
                            self.m.turn("you", text)
                            self.live_words.scan("you", text)
                            self.live_words.delete_from_command(text)
                            self.live_words.manual_from_command(text)
                            if self.skip_backchannel and self._is_backchannel(text):
                                self.emit("status", "Ready · speak naturally", "idle")
                                self.response = False
                                try:
                                    await ws.send(json.dumps({"type": "response.cancel"}))
                                except Exception:
                                    pass
                            else:
                                # server_vad creates the reply itself; no client nudge
                                self.reply_serial += 1
                    elif kind == "response.created":
                        self.current = rid
                        if self.keepalive:
                            self.cancelled.add(rid)
                            try:
                                await ws.send(json.dumps({"type": "response.cancel"}))
                            except Exception:
                                pass
                        else:
                            self.response = True
                            self.emit("turn_start", "coco")
                    elif kind == "response.audio.delta" and not self.keepalive and rid not in self.cancelled:
                        self._speaking = True
                        try:
                            chunk = base64.b64decode(event.get("delta", ""))
                            await asyncio.to_thread(self.audio.write, chunk)
                            cost.note_realtime(seconds_out=len(chunk) / 2.0 / RO)
                            self._last_audio_at = time.monotonic()
                        except Exception:
                            pass
                    elif kind == "response.audio_transcript.delta" and not self.keepalive and rid not in self.cancelled:
                        coco_text += event.get("delta", "")
                        self.live_words.scan("coco", coco_text)
                        self.emit("live", "coco", coco_text)
                    elif kind == "response.audio_transcript.done" and not self.keepalive and rid not in self.cancelled:
                        text = (event.get("transcript") or coco_text).strip()
                        coco_text = ""
                        self.live_words.scan("coco", text)
                        if text:
                            self._last_coco = text
                            self.emit("done", "coco", text)
                            self.m.turn("coco", text)
                    elif kind == "response.done":
                        if rid not in self.cancelled:
                            self.response = False
                            self._speaking = False
                            self._spoke_at = time.monotonic()
                            self.last_response = time.monotonic()
                            if self.keepalive:
                                self.keepalive = False
                            else:
                                self.emit("status", "Ready · speak naturally", "idle")
                                try:
                                    self.emit("cost", cost.end_turn())
                                except Exception:
                                    pass
                        else:
                            self.cancelled.discard(rid)
                    elif kind == "error":
                        message = (event.get("error") or {}).get("message") or "Voice session error"
                        print("[voice] server error:", message)
                        self.emit("system", message[:160])

            await asyncio.gather(send_audio(), recv(), keepalive())
            if generation == self.generation:
                self.ws = self.loop = None
                self.run = False
