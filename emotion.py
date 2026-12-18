"""Emotion for Coco's voice.

Two channels exist, and which one is used depends on the voice:

* Most cosyvoice voices reject ``instruction`` outright (engine 418/428), so
  the feeling has to come from the three knobs they do accept: ``speech_rate``,
  ``pitch_rate`` and ``volume``, plus the silences between sentences.
* A few voices — ``longanyang`` today — take a short Chinese instruction naming
  the emotion.  That channel is far more convincing than any knob, so it is
  used whenever the locked voice supports it (see ``INSTRUCT``).

The model is asked to open each reply with one mood tag::

    [mood:tender] Hey. Rough day?

The tag is stripped before it can reach the screen or the speaker, and the
mood word is turned into prosody here.  That is the whole trick — the same
voice, different body language.
"""

import re

# mood -> the body language that goes with it
MOODS = {
    "warm":    dict(rate=0.97, pitch=1.000, vol=57, gap=0.24),
    "amused":  dict(rate=1.03, pitch=1.038, vol=60, gap=0.16),
    "bright":  dict(rate=1.08, pitch=1.060, vol=64, gap=0.12),
    "curious": dict(rate=1.01, pitch=1.032, vol=58, gap=0.18),
    "tender":  dict(rate=0.90, pitch=0.982, vol=52, gap=0.31),
    "flat":    dict(rate=0.94, pitch=0.974, vol=53, gap=0.26),
    "sharp":   dict(rate=1.05, pitch=0.996, vol=67, gap=0.11),
    "sad":     dict(rate=0.87, pitch=0.952, vol=48, gap=0.35),
}
DEFAULT = "warm"

# mood -> the word cosyvoice's instruct channel understands.  Only the four
# clearly different feelings are mapped; everything else stays neutral, because
# forcing "happy" onto a tired line is worse than leaving it plain.
INSTRUCT = {
    "warm": "neutral",
    "amused": "happy",
    "bright": "happy",
    "curious": "neutral",
    "tender": "neutral",
    "flat": "neutral",
    "sharp": "angry",
    "sad": "sad",
}
INSTRUCT_CN = {
    "neutral": "neutral",
    "happy": "happy",
    "sad": "sad",
    "angry": "angry",
    "surprised": "surprised",
    "fearful": "fearful",
    "disgusted": "disgusted",
}


def instruct(style):
    """The exact string longanyang expects — Chinese, one line, full stop."""
    word = INSTRUCT.get((style or {}).get("mood") or DEFAULT, "neutral")
    return "你说话的情感是%s。" % word

_TAG = re.compile(r"\[\s*(?:mood\s*[:=]\s*)?([a-z]+)\s*\]", re.I)

PROMPT_RULE = (
    "\n\nHow you sound:\n"
    "Open every reply with exactly one mood tag, then talk normally. Pick the one that "
    "matches what you actually feel in that moment: [mood:warm] [mood:amused] "
    "[mood:bright] [mood:curious] [mood:tender] [mood:flat] [mood:sharp] [mood:sad]. "
    "Use [mood:flat] when you are tired or unimpressed, [mood:sharp] when you push back, "
    "[mood:sad] or [mood:tender] when something lands softly. Never write the tag twice, "
    "never explain it, and never mention a mood out loud."
)


def strip_tags(text):
    return _TAG.sub("", str(text or "")).lstrip(" ,.:;-")


def split_mood(text):
    """Return (mood or None, text with every tag removed)."""
    raw = str(text or "")
    mood = None
    for match in _TAG.finditer(raw):
        word = match.group(1).lower()
        if word in MOODS and mood is None:
            mood = word
    return mood, strip_tags(raw)


def gap_for(text):
    """Silence to leave after a sentence, in seconds."""
    t = str(text or "").rstrip()
    if t.endswith("?"):
        return 0.30
    if t.endswith("!"):
        return 0.14
    if t.endswith((",", ";", ":")):
        return 0.10
    if t.endswith("…") or t.endswith("..."):
        return 0.38
    return 0.18


class EmotionState:
    """What she is feeling right now — sticky, and slow to reset.

    A mood set on one turn survives the next one, so she can still be a bit
    stung two sentences later instead of snapping back to cheerful.
    """

    def __init__(self):
        self.mood = DEFAULT
        self.heat = 1.0
        self.idle_turns = 0
        self.history = []

    def observe(self, mood):
        if mood not in MOODS:
            return
        self.history.append(mood)
        del self.history[:-12]
        if mood == self.mood:
            self.heat = min(1.6, self.heat + 0.25)
        else:
            self.mood = mood
            self.heat = 1.0
        self.idle_turns = 0

    def cool(self):
        """Called on a reply that arrived without a tag — drift back to warm."""
        self.idle_turns += 1
        if self.idle_turns >= 2 and self.mood != DEFAULT:
            self.mood = DEFAULT
            self.heat = 0.8

    def style(self, text, base_rate=0.92):
        m = MOODS.get(self.mood, MOODS[DEFAULT])
        rate = base_rate * (m["rate"] / 0.97)
        pitch = m["pitch"]
        vol = m["vol"]
        t = " " + str(text or "").lower() + " "
        # a little shaping inside the sentence, on top of the mood itself
        if t.count("!") >= 2 or any(w in t for w in (" haha", " lol", " yay", " wow", " oh my")):
            rate += 0.04
            pitch += 0.025
        if "?" in t:
            pitch += 0.012
        if any(w in t for w in (" sorry", " i'm sorry", " nervous", " worried", " scared")):
            rate -= 0.04
            pitch -= 0.02
        if any(w in t for w in (" seriously", " come on", " ugh", " stop it", " don't")):
            rate -= 0.01
            pitch += 0.02
            vol += 3
        if "..." in t or "…" in t:
            rate -= 0.04
        gap = gap_for(text) * (m["gap"] / 0.18)
        return dict(
            mood=self.mood,
            rate=round(max(0.78, min(1.16, rate)), 3),
            pitch=round(max(0.93, min(1.10, pitch)), 3),
            vol=int(max(35, min(88, vol))),
            gap=round(max(0.08, min(0.46, gap)), 3),
        )