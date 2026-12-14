"""Post-ASR correction layer: the part that turns "open code" into `opencode`
and "stream control punct py" into `stream_ctl.py`.

Two mechanisms:
  1. alias map   - deterministic multi-word replacements (longest match first)
  2. fuzzy match - single tokens close to a known project term (difflib ratio)
Spoken punctuation for code identifiers is handled explicitly, because that is
what dictation of file names usually sounds like.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULT_LEXICON = {
    "terms": ["opencode", "OmniRoute", "faster-whisper", "stream_ctl.py", "YouTube", "Kick",
              "Python", "PowerShell", "provider", "fallback", "sesiune", "transcriere",
              "whisper.cpp", "llama-server", "Gemini", "AI Studio", "API key", "TTS", "STT",
              "config.json", "voice_bridge.py", "SKILL.md", "model", "prompt", "skill",
              "OBS", "SSH", "server", "loguri", "commit", "branch", "merge", "docker"],
    "aliases": {
        "open code": "opencode", "open kode": "opencode", "open cod": "opencode",
        "open-code": "opencode", "opencod": "opencode", "open coat": "opencode",
        "omni rut": "OmniRoute", "omni route": "OmniRoute", "omniroot": "OmniRoute",
        "omni rută": "OmniRoute", "omni rute": "OmniRoute",
        "faster whisper": "faster-whisper", "faster wisper": "faster-whisper",
        "faster visper": "faster-whisper", "faster wisp r": "faster-whisper",
        "stream control": "stream_ctl", "stream ctl": "stream_ctl", "stream c t l": "stream_ctl",
        "stream central": "stream_ctl", "string control": "stream_ctl",
        "stramcontrol": "stream_ctl", "streamcontrol": "stream_ctl", "stream-control": "stream_ctl",
        "stram control": "stream_ctl", "stram ctl": "stream_ctl",
        "testram": "stream", "testramul": "streamul", "stramul": "streamul", "stram": "stream",
        "llama server": "llama-server", "lama server": "llama-server",
        "ai studio": "AI Studio", "api key": "API key", "api cheie": "API key",
        "you tube": "YouTube", "iutub": "YouTube", "youtube-ul": "YouTube",
        "fall back": "fallback", "fol beac": "fallback", "fallbec": "fallback",
        "skil": "skill", "skill-ul": "skill", "skillul": "skill",
        "sesiunea nouă": "sesiune nouă", "promt": "prompt", "promtul": "prompt",
    },
    "extensions": {".py": ["punct py", "punct . py", "punctpython", "punct pai"],
                   ".json": ["punct json", "punct geison", "punct jsonul"],
                   ".md": ["punct md", "punct em de"],
                   ".js": ["punct js", "punct geies"],
                   ".ts": ["punct ts", "punct ti es"]},
}


def load_lexicon(path: str | None = None) -> dict:
    path = path or os.path.join(HERE, "lexicon.json")
    lex = json.loads(json.dumps(DEFAULT_LEXICON))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        for k, v in user.items():
            if isinstance(v, list) and isinstance(lex.get(k), list):
                lex[k] = sorted(set(lex[k]) | set(v))
            elif isinstance(v, dict) and isinstance(lex.get(k), dict):
                lex[k].update(v)
            else:
                lex[k] = v
    return lex


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def spoken_punctuation(text: str, lex: dict) -> str:
    t = text
    # "voice underscore test" / "voice_underscore_test" -> "voice_test"
    t = re.sub(r"(?i)(?<=\w)\s*[_\s]?underscore[_\s]*(?=\w)", "_", t)
    for ext, variants in lex.get("extensions", {}).items():
        for v in sorted(variants, key=len, reverse=True):
            t = re.sub(rf"(?i)\b{re.escape(v)}\b", ext, t)
    repl = [
        (r"(?i)\blinie jos\b|\bunderscore\b|\bbară jos\b", "_"),
        (r"(?i)\bminus\b|\bcratimă\b", "-"),
        (r"(?i)\bpunct\b", "."),
        (r"(?i)\bvirgulă\b", ","),
        (r"(?i)\bdoi puncte\b", ":"),
        (r"(?i)\bslash\b|\bbară\b", "/"),
        (r"(?i)\bbackslash\b", "\\"),
        (r"(?i)\bparanteză deschisă\b", "("),
        (r"(?i)\bparanteză închisă\b", ")"),
    ]
    for pat, rep in repl:
        t = re.sub(pat, lambda _m, r=rep: r, t)
    t = re.sub(r"\.\s+(py|json|md|js|ts)\b", r".\1", t)
    t = re.sub(r"(?<=\w)\s*_\s*(?=\w)", "_", t)
    t = re.sub(r"_{2,}", "_", t)
    return t


def apply_aliases(text: str, lex: dict) -> str:
    t = text
    items = sorted(lex.get("aliases", {}).items(), key=lambda kv: len(kv[0]), reverse=True)
    for alias, term in items:
        t = re.sub(rf"(?i)(?<![\w-]){re.escape(alias)}(?![\w-])", term, t)
    return t


def fuzzy_terms(text: str, lex: dict, threshold: float = 0.84) -> str:
    canon = {}
    for term in lex.get("terms", []):
        canon.setdefault(_fold(term), term)
    words = re.split(r"(\W+)", text)
    for i, w in enumerate(words):
        if len(w) < 6 or not w.isalpha():
            continue
        f = _fold(w)
        if f in canon:
            words[i] = canon[f]
            continue
        best, score = None, 0.0
        for key, term in canon.items():
            if abs(len(key) - len(f)) > 3:
                continue
            # never rewrite inflected Romanian forms ("providerul", "sesiunea")
            if key in f and len(f) - len(key) <= 4:
                continue
            r = difflib.SequenceMatcher(None, f, key).ratio()
            if r > score:
                best, score = term, r
        if best and score >= threshold:
            words[i] = best
    return "".join(words)


def fix(text: str, lex: dict | None = None) -> str:
    lex = lex or load_lexicon()
    t = spoken_punctuation(text, lex)
    t = apply_aliases(t, lex)
    t = fuzzy_terms(t, lex)
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t


def initial_prompt(lex: dict | None = None) -> str:
    lex = lex or load_lexicon()
    return ("Comandă vocală în română pentru opencode. Termeni: "
            + ", ".join(lex.get("terms", [])[:40]) + ".")


def hotwords(lex: dict | None = None) -> list[str]:
    lex = lex or load_lexicon()
    out = []
    for term in lex.get("terms", []):
        out.append(term.replace("_", " ").replace(".py", " punct py").replace(".json", " punct json"))
    return out
