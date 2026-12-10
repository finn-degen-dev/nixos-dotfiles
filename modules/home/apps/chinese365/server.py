#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import html
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import requests
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel

try:
    import edge_tts  # type: ignore
except Exception:
    edge_tts = None

try:
    import jieba  # type: ignore
except Exception:
    jieba = None

try:
    import genanki  # type: ignore
except Exception:
    genanki = None


DATA_DIR = Path(os.environ.get("CHINESE365_DATA_DIR") or (Path.home() / "Notes" / "chinese"))
STATIC_DIR = Path(os.environ.get("CHINESE365_STATIC_DIR") or Path(__file__).resolve().parent)
DAYS_DIR = DATA_DIR / "days"
AUDIO_DIR = DATA_DIR / "audio"
LEECHES_DIR = DATA_DIR / "leeches"
STATE_FILE = DATA_DIR / "state.json"
BLUEPRINT_JSON = DATA_DIR / "blueprint.json"
BLUEPRINT_MD = DATA_DIR / "blueprint.md"

GEMINI_KEYS_FILE = Path(os.environ.get("CHINESE365_GEMINI_KEYS_FILE") or "")
OMNIROUTE_ENV = Path(os.environ.get("CHINESE365_OMNIROUTE_ENV") or (Path.home() / ".config" / "omniroute" / "sops.env"))

DEFAULT_MODELS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
]

DEFAULT_STATE: dict[str, Any] = {
    "current_day": 1,
    "completed_days": [],
    "anki_url": "http://127.0.0.1:8766",
    "anki_deck": "Chinese 365",
    "anki_leech_query": "rated:3:1",
    "due_guard_limit": 60,
    "voice_primary": "zh-CN-XiaoxiaoNeural",
    "voice_secondary": "zh-CN-YunxiNeural",
    "gemini_model": "",
    "learner_level": "beginner (~100 words)",
}

DEFAULT_PHASES: list[dict[str, Any]] = [
    {"month": 1, "days": [1, 30], "theme": "Tones, Survival & Daily Life", "cefr": "Pre-A1 -> A1", "channel": "Comprehensible Chinese — Absolute Beginner / Tone Pairs", "url": "https://www.youtube.com/@comprehensiblechinese"},
    {"month": 2, "days": [31, 60], "theme": "Food, Shopping & Getting Around", "cefr": "A1", "channel": "Lazy Chinese — Beginner Comprehensible Input", "url": "https://www.youtube.com/@LazyChinese"},
    {"month": 3, "days": [61, 90], "theme": "Friends, Hobbies & Tech Life", "cefr": "A1 -> A2", "channel": "Mandarin Click — Slow Chinese Stories", "url": "https://www.youtube.com/@MandarinClick"},
    {"month": 4, "days": [91, 120], "theme": "Travel, Weather & Plans", "cefr": "A2", "channel": "Lazy Chinese — Upper Beginner", "url": "https://www.youtube.com/@LazyChinese"},
    {"month": 5, "days": [121, 150], "theme": "Work, University & Goals", "cefr": "A2+", "channel": "Shuoshuo Chinese — Natural Spoken Patterns", "url": "https://www.youtube.com/@ShuoshuoChinese"},
    {"month": 6, "days": [151, 180], "theme": "Stories, Opinions & Culture", "cefr": "B1", "channel": "Mandarin Corner — Real Street Interviews", "url": "https://www.youtube.com/@MandarinCorner2"},
    {"month": 7, "days": [181, 210], "theme": "Gaming, Tech & Internet Chinese", "cefr": "B1", "channel": "Dashu Mandarin Podcast", "url": "https://www.youtube.com/@dashumandarin"},
    {"month": 8, "days": [211, 240], "theme": "Health, Habits & Productivity", "cefr": "B1+", "channel": "TeaTime Chinese Podcast", "url": "https://teatimechinese.com/"},
    {"month": 9, "days": [241, 270], "theme": "Finance, Careers & Future", "cefr": "B1 -> B2", "channel": "Dashu Mandarin — Full-Speed Discussions", "url": "https://www.youtube.com/@dashumandarin"},
    {"month": 10, "days": [271, 300], "theme": "Science, AI & Coding in Chinese", "cefr": "B2", "channel": "Native Bilibili / YouTube Tech Channels", "url": "https://www.youtube.com/results?search_query=科技+评测+中文"},
    {"month": 11, "days": [301, 330], "theme": "News, Debates & Nuance", "cefr": "B2", "channel": "Native Chinese Podcasts & Vlogs", "url": "https://www.youtube.com/results?search_query=中文+播客"},
    {"month": 12, "days": [331, 365], "theme": "Full Native Fluency & Synthesis", "cefr": "B2+", "channel": "Unassisted Native Media", "url": "https://www.youtube.com/results?search_query=纪录片+中文"},
]

CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
TAG_RE = re.compile(r"<[^>]+>")
SOUND_RE = re.compile(r"\[sound:[^\]]+\]")

BATCH_LOCK = threading.Lock()
BATCH_JOB: dict[str, Any] = {
    "running": False,
    "start_day": 0,
    "end_day": 0,
    "current_day": 0,
    "completed": 0,
    "total": 0,
    "error": "",
    "cancel": False,
}

app = FastAPI(title="Chinese 365")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DAYS_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    LEECHES_DIR.mkdir(parents=True, exist_ok=True)


def load_state() -> dict[str, Any]:
    ensure_dirs()
    state = dict(DEFAULT_STATE)
    if STATE_FILE.is_file():
        try:
            loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state.update(loaded)
        except Exception:
            pass
    return state


def save_state(state: dict[str, Any]) -> None:
    ensure_dirs()
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def load_blueprint() -> dict[str, Any]:
    ensure_dirs()
    if BLUEPRINT_JSON.is_file():
        try:
            data = json.loads(BLUEPRINT_JSON.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def clean_key_token(token: str) -> str:
    token = token.strip()
    while True:
        prev = token
        token = token.strip("[]()'\" \t\r\n")
        if token.startswith('\\"') and token.endswith('\\"'):
            token = token[2:-2]
        if token.startswith("\\'") and token.endswith("\\'"):
            token = token[2:-2]
        token = token.strip("[]()'\" \t\r\n")
        if token == prev:
            break
    return token


def split_keys(raw_val: str) -> list[str]:
    raw_val = raw_val.strip()
    if not raw_val:
        return []
    try:
        parsed = json.loads(raw_val)
        if isinstance(parsed, str):
            try:
                parsed = json.loads(parsed)
            except Exception:
                pass
        if isinstance(parsed, list):
            return [clean_key_token(str(x)) for x in parsed if clean_key_token(str(x))]
        if isinstance(parsed, str) and parsed.strip():
            raw_val = parsed.strip()
    except Exception:
        pass
    out: list[str] = []
    for part in re.split(r"[,\s;]+", raw_val):
        tok = clean_key_token(part)
        if tok and not tok.startswith("#"):
            out.append(tok)
    return out


def load_gemini_keys() -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()

    def add_raw(raw: str) -> None:
        for k in split_keys(raw):
            if k not in seen:
                seen.add(k)
                keys.append(k)

    env_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEYS") or ""
    if env_key:
        add_raw(env_key)

    if str(GEMINI_KEYS_FILE) and GEMINI_KEYS_FILE.is_file():
        add_raw(GEMINI_KEYS_FILE.read_text(encoding="utf-8", errors="ignore"))

    if not keys and OMNIROUTE_ENV.is_file():
        for line in OMNIROUTE_ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("GEMINI_API_KEYS="):
                add_raw(line.split("=", 1)[1])

    return keys


def extract_json_object(raw: str) -> Any:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        pass
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch in "{[":
            try:
                obj, _ = decoder.raw_decode(text[idx:])
                return obj
            except json.JSONDecodeError:
                continue
    raise ValueError("Model response did not contain valid JSON.")


def call_gemini_json(prompt: str, system_instruction: str = "", temperature: float = 0.65) -> tuple[Any, str]:
    keys = load_gemini_keys()
    if not keys:
        raise HTTPException(
            status_code=400,
            detail="No Gemini API key found in SOPS secret 'gemini_api_keys'. Run 'sops-edit' and 'nrs'.",
        )

    state = load_state()
    preferred = (state.get("gemini_model") or "").strip()
    models = ([preferred] if preferred else []) + [m for m in DEFAULT_MODELS if m != preferred]

    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": temperature,
        },
    }
    if system_instruction:
        body["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    errors: list[str] = []
    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for key_idx, api_key in enumerate(keys, start=1):
            try:
                resp = requests.post(
                    url,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": api_key,
                    },
                    json=body,
                    timeout=75,
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    cands = payload.get("candidates") or []
                    if not cands:
                        errors.append(f"{model}#k{key_idx}: empty candidates")
                        continue
                    parts = (cands[0].get("content") or {}).get("parts") or []
                    raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
                    parsed = extract_json_object(raw_text)
                    return parsed, model
                if resp.status_code == 404:
                    errors.append(f"{model}: 404 model not found")
                    break
                if resp.status_code in (429, 500, 502, 503):
                    errors.append(f"{model}#k{key_idx}: HTTP {resp.status_code}")
                    continue
                err_txt = resp.text[:220]
                errors.append(f"{model}#k{key_idx}: HTTP {resp.status_code} {err_txt}")
            except Exception as exc:
                errors.append(f"{model}#k{key_idx}: {exc}")

    raise HTTPException(
        status_code=502,
        detail="Gemini API request failed across all configured keys/models: " + " | ".join(errors[:4]),
    )


def day_json_path(day: int) -> Path:
    return DAYS_DIR / f"day-{day:03d}.json"


def day_md_path(day: int) -> Path:
    return DAYS_DIR / f"day-{day:03d}.md"


def load_day(day: int) -> dict[str, Any] | None:
    p = day_json_path(day)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_day_markdown(data: dict[str, Any]) -> None:
    day = int(data["day"])
    lines = [
        f"# Chinese 365 — Day {day:03d}: {data.get('title', '')}",
        "",
        f"- **Phase:** Month {data.get('month', 1)} ({data.get('theme', '')})",
        f"- **Grammar:** {data.get('grammar', {}).get('pattern', '')}",
        f"- **Generated with:** `{data.get('model', 'gemini')}`",
        "",
        "## New Vocabulary",
        "| Hanzi | Pinyin | Meaning | Hint |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for w in data.get("vocab", []):
        lines.append(
            f"| {w.get('hanzi', '')} | {w.get('pinyin', '')} | {w.get('meaning', '')} | {w.get('component_hint', '')} |"
        )

    gram = data.get("grammar") or {}
    lines.extend([
        "",
        f"## Micro-Grammar: {gram.get('pattern', '')}",
        gram.get("intuition", ""),
        "",
    ])
    for ex in gram.get("examples", []):
        lines.append(f"- {ex.get('hanzi', '')} ({ex.get('pinyin', '')}) — {ex.get('en', '')}")

    media = data.get("media") or {}
    if media.get("title"):
        lines.extend([
            "",
            "## Watch / Listen",
            f"- **{media.get('title')}**: {media.get('url', '')}",
            f"- {media.get('note', '')}",
        ])

    story = data.get("story") or {}
    lines.extend([
        "",
        f"## Reading: {story.get('title_zh', '')} ({story.get('title_en', '')})",
        "",
    ])
    for s in story.get("sentences", []):
        sp = f"**{s['speaker']}:** " if s.get("speaker") else ""
        lines.append(f"{sp}{s.get('hanzi', '')}")
    lines.extend(["", "<details><summary>Pinyin & Translation</summary>", ""])
    for s in story.get("sentences", []):
        lines.append(f"- {s.get('pinyin', '')} — *{s.get('en', '')}*")
    lines.append("</details>")

    out_prompt = data.get("output_prompt") or {}
    lines.extend([
        "",
        "## 2-Minute Output",
        f"- {out_prompt.get('prompt_zh', '')} ({out_prompt.get('prompt_en', '')})",
        "",
        "## 10-Minute Emergency Fallback",
        f"- {data.get('emergency_fallback', 'Review due Anki cards + listen to today story once.')}",
        "",
    ])
    day_md_path(day).write_text("\n".join(lines), encoding="utf-8")


def save_day(data: dict[str, Any]) -> None:
    ensure_dirs()
    day = int(data["day"])
    p = day_json_path(day)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    write_day_markdown(data)


def collect_prior_vocab(before_day: int) -> tuple[list[str], dict[int, list[str]]]:
    all_words: list[str] = []
    seen: set[str] = set()
    by_day: dict[int, list[str]] = {}
    for d in range(1, max(1, before_day)):
        item = load_day(d)
        if not item:
            continue
        day_words: list[str] = []
        for w in item.get("vocab", []):
            hz = str(w.get("hanzi") or "").strip()
            if hz:
                day_words.append(hz)
                if hz not in seen:
                    seen.add(hz)
                    all_words.append(hz)
        if day_words:
            by_day[d] = day_words
    return all_words, by_day


def pick_spaced_review_words(day: int, by_day: dict[int, list[str]]) -> list[str]:
    offsets = [1, 3, 7, 14, 30, 60]
    picked: list[str] = []
    seen: set[str] = set()
    for off in offsets:
        target = day - off
        if target in by_day:
            for w in by_day[target][:2]:
                if w not in seen:
                    seen.add(w)
                    picked.append(w)
    return picked[:10]


def phase_for_day(day: int, blueprint: dict[str, Any]) -> dict[str, Any]:
    month = min(12, max(1, ((day - 1) // 30) + 1))
    default_phase = DEFAULT_PHASES[month - 1]

    bp_months = blueprint.get("months") or blueprint.get("phases") or []
    if isinstance(bp_months, list):
        for m in bp_months:
            if isinstance(m, dict) and int(m.get("month", 0) or 0) == month:
                merged = dict(default_phase)
                merged.update({k: v for k, v in m.items() if v})
                return merged

    return default_phase


def grammar_for_day(day: int, blueprint: dict[str, Any]) -> dict[str, Any] | None:
    sched = blueprint.get("grammar_schedule") or blueprint.get("grammar") or []
    if isinstance(sched, list):
        exact = None
        latest_prior = None
        for entry in sched:
            if not isinstance(entry, dict):
                continue
            dnum = int(entry.get("day") or entry.get("day_number") or 0)
            if dnum == day:
                exact = entry
                break
            if 0 < dnum < day:
                latest_prior = entry
        return exact or latest_prior
    if isinstance(sched, dict):
        if str(day) in sched:
            v = sched[str(day)]
            return v if isinstance(v, dict) else {"pattern": str(v)}
    return None


def compute_i_plus_one_coverage(sentences: list[dict[str, Any]], allowed_words: set[str]) -> float:
    allowed_chars = set("".join(allowed_words))
    all_text = "".join(str(s.get("hanzi") or "") for s in sentences)
    cjk_chunks = CJK_RE.findall(all_text)
    if not cjk_chunks:
        return 1.0
    if jieba is not None and allowed_words:
        tokens: list[str] = []
        for chunk in cjk_chunks:
            tokens.extend(t for t in jieba.cut(chunk) if CJK_RE.search(t))
        if not tokens:
            return 1.0
        known = sum(1 for t in tokens if (t in allowed_words or all(ch in allowed_chars for ch in t)))
        return known / len(tokens)
    chars = list("".join(cjk_chunks))
    if not chars:
        return 1.0
    known_c = sum(1 for ch in chars if ch in allowed_chars)
    return known_c / len(chars)


def find_vocab_duplicates(vocab: Any, forbidden_words: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    if not isinstance(vocab, list):
        return [], []
    clean: list[dict[str, Any]] = []
    seen_hz: set[str] = set()
    dups: list[str] = []
    for w in vocab:
        if not isinstance(w, dict):
            continue
        hz = str(w.get("hanzi") or "").strip()
        if not hz:
            continue
        if hz in seen_hz:
            dups.append(hz)
            continue
        seen_hz.add(hz)
        if hz in forbidden_words:
            dups.append(hz)
        else:
            clean.append(w)
    return clean, dups


def generate_day_lesson(day: int) -> dict[str, Any]:
    if not (1 <= day <= 365):
        raise HTTPException(status_code=400, detail="Day must be between 1 and 365.")

    state = load_state()
    blueprint = load_blueprint()
    phase = phase_for_day(day, blueprint)
    bp_grammar = grammar_for_day(day, blueprint)
    prior_words, by_day = collect_prior_vocab(day)
    anki_words = fetch_anki_known_words(exclude_day=day)
    forbidden_list = list(prior_words)
    seen_forbidden = set(prior_words)
    for w in sorted(anki_words):
        if w not in seen_forbidden:
            seen_forbidden.add(w)
            forbidden_list.append(w)
    forbidden_words = seen_forbidden
    review_words = pick_spaced_review_words(day, by_day)

    month = min(12, max(1, ((day - 1) // 30) + 1))
    story_len = "5-7 short sentences (60-110 chars)" if day <= 30 else (
        "6-9 sentences (110-180 chars)" if day <= 120 else "8-12 sentences (180-280 chars)"
    )

    known_preview = ", ".join(forbidden_list[-350:]) if forbidden_list else "(Day 1 — start with core survival words)"
    review_preview = ", ".join(review_words) if review_words else "(none yet)"
    grammar_hint = json.dumps(bp_grammar, ensure_ascii=False) if bp_grammar else "Choose the next logical high-frequency spoken Mandarin grammar pattern for this day."
    tone_note = (
        f"Because this is Day {day} (Days 1-20), also include a 4-item tone_drill focusing on natural 2-syllable Mandarin tone pairs."
        if day <= 20
        else "tone_drill may be an empty list []."
    )

    system_inst = (
        "You are an elite Mandarin Chinese teacher building a 365-day Comprehensible Input (i+1) course "
        "for a 19-year-old native German / fluent English tech-savvy learner. "
        "Use natural, modern Simplified Mandarin (普通话). NEVER invent fake URLs. Return strict JSON only."
    )

    prompt = f"""Generate Day {day} of 365.
Month: {month} | Theme: {phase.get('theme')} | Target CEFR: {phase.get('cefr')}
Learner starting profile: {state.get('learner_level')}
Suggested media source for this phase: {phase.get('channel')} ({phase.get('url')})
Grammar guidance: {grammar_hint}
{tone_note}

FORBIDDEN WORDS for "vocab" (already taught in earlier days OR already in the learner's Anki deck — DO NOT put ANY of these in "vocab", though you may freely use them in the story):
{known_preview}

Spaced-repetition review words to weave naturally into today's story:
{review_preview}

Requirements:
1. Pick exactly 8 brand-new, high-frequency spoken Mandarin words fitting Day {day}. Every single "hanzi" in "vocab" MUST be distinct and MUST NOT appear anywhere in FORBIDDEN WORDS above.
2. Write ONE engaging, connected mini-story or 2-person dialogue ({story_len}) that uses ALL 8 new words + as many of the review words as natural, while keeping ≥90% of other words within previously taught/Anki vocabulary or basic A1 glue words.
3. For EVERY sentence in the story, provide a `tokens` array splitting the sentence cleanly into words/punctuation so the UI can show instant hover pinyin & English! Punctuation tokens have empty pinyin/en.
4. Return ONLY valid JSON matching this exact schema:
{{
  "day": {day},
  "month": {month},
  "theme": "{phase.get('theme')}",
  "title": "Short catchy English + Chinese title",
  "vocab": [
    {{
      "hanzi": "你好",
      "pinyin": "nǐ hǎo",
      "meaning": "hello",
      "component_hint": "Optional 1-line character logic",
      "example_zh": "你好，请问你在哪儿？",
      "example_pinyin": "Nǐ hǎo, qǐngwèn nǐ zài nǎr?",
      "example_en": "Hello, may I ask where you are?"
    }}
  ],
  "tone_drill": [
    {{"pair": "3+3 -> 2+3", "hanzi": "你好", "pinyin": "nǐ hǎo (ní hǎo)", "en": "hello"}}
  ],
  "grammar": {{
    "pattern": "Pattern name (e.g. Subject + 在 + Verb)",
    "intuition": "Crisp 2-sentence plain-English explanation with zero academic jargon.",
    "examples": [
      {{"hanzi": "...", "pinyin": "...", "en": "..."}}
    ]
  }},
  "media": {{
    "title": "Exact concrete listening/watching task for 5-10 min",
    "url": "{phase.get('url')}",
    "note": "What to listen for while watching"
  }},
  "story": {{
    "title_zh": "...",
    "title_en": "...",
    "sentences": [
      {{
        "speaker": "A",
        "hanzi": "...",
        "pinyin": "...",
        "en": "...",
        "tokens": [
          {{"hanzi": "我", "pinyin": "wǒ", "en": "I / me"}},
          {{"hanzi": "。", "pinyin": "", "en": ""}}
        ]
      }}
    ]
  }},
  "output_prompt": {{
    "prompt_zh": "Short question in Chinese using today's vocab",
    "prompt_pinyin": "...",
    "prompt_en": "Short English translation + instruction (write 2-3 sentences)"
  }},
  "emergency_fallback": "10-minute bad-day version for today"
}}
"""

    parsed, used_model = call_gemini_json(prompt, system_instruction=system_inst, temperature=0.65)
    if not isinstance(parsed, dict) or not parsed.get("vocab") or not (parsed.get("story") or {}).get("sentences"):
        raise HTTPException(status_code=502, detail="Gemini returned an incomplete lesson structure.")

    # Reject and repair any vocab items that duplicate prior days or existing Anki cards
    for _attempt in range(2):
        clean_vocab, dups = find_vocab_duplicates(parsed.get("vocab"), forbidden_words)
        if not dups and len(clean_vocab) >= 8:
            parsed["vocab"] = clean_vocab[:8]
            break

        kept_hz = [str(w.get("hanzi") or "").strip() for w in clean_vocab]
        needed = max(0, 8 - len(clean_vocab))
        repair_prompt = (
            f"Validation error in Day {day} JSON:\n"
            f"- Forbidden/duplicate words that MUST BE REMOVED from `vocab`: {', '.join(dups) or '(none)'}\n"
            f"- Keep these valid new words ({len(kept_hz)}): {', '.join(kept_hz) or '(none)'}\n"
            f"- Pick {needed} DIFFERENT high-frequency HSK 1-3 words NOT in this forbidden list: {known_preview}\n"
            f"Return the COMPLETE corrected JSON with exactly 8 unique non-forbidden words in `vocab` and update `story` so all 8 final words appear naturally.\n\n"
            f"Current JSON:\n{json.dumps(parsed, ensure_ascii=False)}"
        )
        try:
            reparsed, used_model = call_gemini_json(repair_prompt, system_instruction=system_inst, temperature=0.55)
            if isinstance(reparsed, dict) and reparsed.get("vocab") and (reparsed.get("story") or {}).get("sentences"):
                parsed = reparsed
        except Exception:
            break
    else:
        clean_vocab, dups = find_vocab_duplicates(parsed.get("vocab"), forbidden_words)
        if not dups and clean_vocab:
            parsed["vocab"] = clean_vocab[:8]

    new_words = {str(w.get("hanzi") or "").strip() for w in parsed.get("vocab", []) if w.get("hanzi")}
    allowed = set(prior_words) | anki_words | new_words
    cov = compute_i_plus_one_coverage(parsed["story"]["sentences"], allowed) if (prior_words or anki_words) else 1.0

    # If Day > 5 has too many unfamiliar words, do one tighter rewrite pass of the story
    if day > 5 and cov < 0.72:
        retry_prompt = (
            f"The previous Day {day} story used too many advanced words (coverage={cov:.0%}). "
            f"Rewrite ONLY the `story` inside the JSON object keeping the exact same 8 `vocab` items and `grammar`, "
            f"making the story simpler so at least 90% of words come from: {', '.join(list(allowed)[-260:])}.\n\n"
            f"Original JSON:\n{json.dumps(parsed, ensure_ascii=False)}"
        )
        try:
            reparsed, used_model = call_gemini_json(retry_prompt, system_instruction=system_inst, temperature=0.45)
            if isinstance(reparsed, dict) and (reparsed.get("story") or {}).get("sentences"):
                reparsed["vocab"] = parsed["vocab"]
                parsed = reparsed
                cov = compute_i_plus_one_coverage(parsed["story"]["sentences"], allowed)
        except Exception:
            pass

    parsed["day"] = day
    parsed["month"] = month
    parsed["model"] = used_model
    parsed["coverage"] = round(cov, 3)
    parsed["generated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    parsed["review_words"] = review_words
    save_day(parsed)
    return parsed


def anki_invoke(action: str, params: dict[str, Any] | None = None, url: str | None = None, timeout: float = 4.0) -> Any:
    state = load_state()
    candidates = [url] if url else [state.get("anki_url") or "http://127.0.0.1:8766"]
    for fallback in ("http://127.0.0.1:8766", "http://127.0.0.1:8765"):
        if fallback not in candidates:
            candidates.append(fallback)

    payload: dict[str, Any] = {"action": action, "version": 6}
    if params:
        payload["params"] = params

    last_err = "AnkiConnect unreachable"
    for target in candidates:
        try:
            r = requests.post(target, json=payload, timeout=timeout)
            if r.status_code != 200:
                last_err = f"{target} returned HTTP {r.status_code}"
                continue
            data = r.json()
            if not isinstance(data, dict) or ("result" not in data and "error" not in data):
                last_err = f"{target} is not AnkiConnect"
                continue
            if data.get("error"):
                raise RuntimeError(str(data["error"]))
            return data.get("result")
        except RuntimeError:
            raise
        except Exception as exc:
            last_err = f"{target}: {exc}"
    raise RuntimeError(last_err)


def probe_anki() -> dict[str, Any]:
    state = load_state()
    configured = state.get("anki_url") or "http://127.0.0.1:8766"
    candidates = [configured] + [u for u in ("http://127.0.0.1:8766", "http://127.0.0.1:8765") if u != configured]

    for url in candidates:
        try:
            ver = anki_invoke("version", url=url, timeout=2.5)
            if isinstance(ver, int):
                deck = state.get("anki_deck") or "Chinese 365"
                due_cards = anki_invoke("findCards", {"query": f'deck:"{deck}" is:due'}, url=url, timeout=4.0) or []
                all_due = anki_invoke("findCards", {"query": "is:due"}, url=url, timeout=4.0) or []
                leech_query = state.get("anki_leech_query") or "rated:3:1"
                leech_cards = anki_invoke("findCards", {"query": leech_query}, url=url, timeout=4.0) or []
                return {
                    "connected": True,
                    "url": url,
                    "version": ver,
                    "deck": deck,
                    "deck_due": len(due_cards),
                    "total_due": len(all_due),
                    "leech_count": len(leech_cards),
                }
        except Exception:
            continue

    return {
        "connected": False,
        "url": configured,
        "hint": 'Install AnkiConnect (2055492159) in Anki, set "webBindPort": 8766 (port 8765 is used by Employment Tracker), and keep Anki open.',
    }


def strip_anki_field(val: str) -> str:
    txt = SOUND_RE.sub("", val or "")
    txt = TAG_RE.sub(" ", txt)
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def extract_cjk_vocab_from_fields(fields: dict[str, Any]) -> str:
    word_keys = ("Hanzi", "Simplified", "Word", "Expression", "Vocabulary", "Target", "Front")
    for k in word_keys:
        if k in fields:
            cleaned = strip_anki_field(fields[k].get("value", ""))
            m = CJK_RE.findall(cleaned)
            if m:
                word = "".join(m)
                if 1 <= len(word) <= 8:
                    return word
    for fobj in fields.values():
        cleaned = strip_anki_field(fobj.get("value", ""))
        m = CJK_RE.findall(cleaned)
        if m:
            word = "".join(m)
            if 1 <= len(word) <= 6:
                return word
    return ""


def fetch_anki_known_words(exclude_day: int | None = None, limit_other_decks: int = 800) -> set[str]:
    status = probe_anki()
    if not status.get("connected"):
        return set()
    url = status["url"]
    state = load_state()
    deck = state.get("anki_deck") or "Chinese 365"
    exclude_tag = f"chinese365::day{exclude_day:03d}" if exclude_day is not None else ""

    known: set[str] = set()
    try:
        deck_note_ids = anki_invoke("findNotes", {"query": f'deck:"{deck}"'}, url=url, timeout=4.0) or []
        for i in range(0, len(deck_note_ids), 250):
            batch = deck_note_ids[i:i + 250]
            infos = anki_invoke("notesInfo", {"notes": batch}, url=url, timeout=6.0) or []
            for info in infos:
                tags = info.get("tags") or []
                if exclude_tag and exclude_tag in tags:
                    other_day_tags = [t for t in tags if t.startswith("chinese365::day") and t != exclude_tag]
                    if not other_day_tags:
                        continue
                word = extract_cjk_vocab_from_fields(info.get("fields") or {})
                if word:
                    known.add(word)
    except Exception:
        pass

    try:
        other_cards = anki_invoke(
            "findCards",
            {"query": f'-deck:"{deck}" -is:suspended re:[一-龥]'},
            url=url,
            timeout=4.0,
        ) or []
        for i in range(0, min(len(other_cards), limit_other_decks), 250):
            batch = other_cards[i:i + 250]
            infos = anki_invoke("cardsInfo", {"cards": batch}, url=url, timeout=6.0) or []
            for info in infos:
                word = extract_cjk_vocab_from_fields(info.get("fields") or {})
                if word:
                    known.add(word)
    except Exception:
        pass

    return known


def extract_cjk_word_from_card(card_info: dict[str, Any]) -> dict[str, Any] | None:
    fields = card_info.get("fields") or {}
    preferred_keys = ("Hanzi", "Simplified", "Word", "Expression", "Vocabulary", "Front", "Sentence", "Text")
    hanzi = ""
    meaning = ""
    pinyin = ""

    for k in preferred_keys:
        if k in fields:
            cleaned = strip_anki_field(fields[k].get("value", ""))
            m = CJK_RE.findall(cleaned)
            if m:
                hanzi = "".join(m)[:16]
                break

    if not hanzi:
        for fobj in fields.values():
            cleaned = strip_anki_field(fobj.get("value", ""))
            m = CJK_RE.findall(cleaned)
            if m:
                hanzi = "".join(m)[:16]
                break

    if not hanzi:
        return None

    for k in ("Pinyin", "Reading", "Pronunciation"):
        if k in fields:
            pinyin = strip_anki_field(fields[k].get("value", ""))[:60]
            break

    for k in ("Meaning", "English", "Definition", "Translation", "Back", "Glossary"):
        if k in fields:
            meaning = strip_anki_field(fields[k].get("value", ""))[:100]
            break

    return {
        "hanzi": hanzi,
        "pinyin": pinyin,
        "meaning": meaning,
        "lapses": int(card_info.get("lapses") or 0),
        "deck": str(card_info.get("deckName") or ""),
    }


def fetch_anki_leeches(limit: int = 12, status: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    status = status or probe_anki()
    if not status.get("connected"):
        return []
    url = status["url"]
    state = load_state()
    queries = [
        state.get("anki_leech_query") or "rated:3:1",
        "rated:7:1",
        "prop:lapses>=2",
    ]
    seen_words: set[str] = set()
    leeches: list[dict[str, Any]] = []

    for q in queries:
        try:
            card_ids = anki_invoke("findCards", {"query": q}, url=url, timeout=4.0) or []
            if not card_ids:
                continue
            infos = anki_invoke("cardsInfo", {"cards": card_ids[:60]}, url=url, timeout=6.0) or []
            infos.sort(key=lambda c: int(c.get("lapses") or 0), reverse=True)
            for info in infos:
                extracted = extract_cjk_word_from_card(info)
                if not extracted or extracted["hanzi"] in seen_words:
                    continue
                seen_words.add(extracted["hanzi"])
                leeches.append(extracted)
                if len(leeches) >= limit:
                    return leeches
            if leeches:
                return leeches
        except Exception:
            continue
    return leeches


async def synthesize_tts_mp3(text: str, voice: str = "zh-CN-XiaoxiaoNeural", rate: str = "+0%") -> Path:
    ensure_dirs()
    clean_text = text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Empty text")
    key = hashlib.sha256(f"{voice}|{rate}|{clean_text}".encode("utf-8")).hexdigest()[:20]
    out_mp3 = AUDIO_DIR / f"{key}.mp3"
    if out_mp3.is_file() and out_mp3.stat().st_size > 256:
        return out_mp3

    tmp_mp3 = out_mp3.with_suffix(".tmp.mp3")
    last_err = ""
    if edge_tts is not None:
        try:
            comm = edge_tts.Communicate(clean_text, voice=voice, rate=rate)
            await comm.save(str(tmp_mp3))
            if tmp_mp3.is_file() and tmp_mp3.stat().st_size > 256:
                os.replace(tmp_mp3, out_mp3)
                return out_mp3
        except Exception as exc:
            last_err = str(exc)
            tmp_mp3.unlink(missing_ok=True)

    # Fallback via uvx if edge-tts wasn't in nixpkgs python packages or failed
    try:
        proc = await asyncio.create_subprocess_exec(
            "uvx", "edge-tts", "--voice", voice, f"--rate={rate}", "--text", clean_text, "--write-media", str(tmp_mp3),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode == 0 and tmp_mp3.is_file() and tmp_mp3.stat().st_size > 256:
            os.replace(tmp_mp3, out_mp3)
            return out_mp3
        last_err = stderr.decode("utf-8", "ignore")[:160] or last_err
    except Exception as exc:
        last_err = str(exc) or last_err
    finally:
        tmp_mp3.unlink(missing_ok=True)

    raise HTTPException(status_code=502, detail=f"TTS unavailable: {last_err}")


def ensure_anki_model(url: str) -> None:
    models = anki_invoke("modelNames", url=url) or []
    if "Chinese365" in models:
        return
    css = """
.card {
  font-family: "Source Han Serif SC", "Noto Serif CJK SC", "Noto Sans CJK SC", serif;
  background-color: #0d0e11;
  color: #e6e6ea;
  text-align: center;
  padding: 28px;
}
.hanzi { font-size: 56px; font-weight: 600; letter-spacing: 2px; margin-bottom: 12px; }
.pinyin { font-family: "JetBrainsMono Nerd Font", monospace; font-size: 22px; color: #5b9bff; margin-bottom: 10px; }
.meaning { font-family: "JetBrainsMono Nerd Font", monospace; font-size: 20px; color: #3bb36a; margin-bottom: 16px; }
.hint { font-family: "JetBrainsMono Nerd Font", monospace; font-size: 13px; color: #8c8f9a; margin-bottom: 18px; }
.example { font-size: 24px; margin-top: 16px; padding-top: 16px; border-top: 1px solid #27282f; }
.ex-sub { font-family: "JetBrainsMono Nerd Font", monospace; font-size: 14px; color: #b5b7c0; margin-top: 6px; }
"""
    anki_invoke(
        "createModel",
        {
            "modelName": "Chinese365",
            # Hanzi must be field #0 because Anki uses the first field as the uniqueness key
            "inOrderFields": [
                "Hanzi", "Day", "Pinyin", "Meaning", "Component",
                "Example", "ExamplePinyin", "ExampleMeaning", "Audio", "ExampleAudio",
            ],
            "css": css,
            "cardTemplates": [
                {
                    "Name": "Recognition",
                    "Front": '<div class="hanzi">{{Hanzi}}</div><div class="example">{{Example}}</div>',
                    "Back": (
                        '<div class="hanzi">{{Hanzi}}</div>'
                        '<div class="pinyin">{{Pinyin}}</div>'
                        '<div class="meaning">{{Meaning}}</div>'
                        '{{#Component}}<div class="hint">{{Component}}</div>{{/Component}}'
                        '{{Audio}}'
                        '<div class="example">{{Example}}</div>'
                        '<div class="ex-sub">{{ExamplePinyin}}</div>'
                        '<div class="ex-sub">{{ExampleMeaning}}</div>'
                        '{{ExampleAudio}}'
                    ),
                }
            ],
        },
        url=url,
    )


class BlueprintPayload(BaseModel):
    raw: str


class LeechStoryPayload(BaseModel):
    words: list[str] | None = None
    day: int | None = None


class OutputCheckPayload(BaseModel):
    day: int
    response: str


class SettingsPayload(BaseModel):
    current_day: int | None = None
    anki_url: str | None = None
    anki_deck: str | None = None
    anki_leech_query: str | None = None
    due_guard_limit: int | None = None
    voice_primary: str | None = None
    voice_secondary: str | None = None
    gemini_model: str | None = None
    learner_level: str | None = None


class BatchPayload(BaseModel):
    start_day: int
    end_day: int
    overwrite: bool = False


class SyncDayPayload(BaseModel):
    force: bool = False


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_file = STATIC_DIR / "index.html"
    return HTMLResponse(html_file.read_text(encoding="utf-8"))


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True}


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    state = load_state()
    generated_days = sorted(
        int(m.group(1))
        for p in DAYS_DIR.glob("day-*.json")
        if (m := re.match(r"^day-(\d{3})\.json$", p.name))
    )
    completed = sorted({int(d) for d in state.get("completed_days", [])})
    return {
        "state": state,
        "generated_days": generated_days,
        "completed_days": completed,
        "has_blueprint": BLUEPRINT_JSON.is_file() or BLUEPRINT_MD.is_file(),
        "gemini_key_count": len(load_gemini_keys()),
        "default_models": DEFAULT_MODELS,
        "anki": probe_anki(),
        "batch_job": dict(BATCH_JOB),
    }


@app.post("/api/settings")
def api_update_settings(payload: SettingsPayload) -> dict[str, Any]:
    state = load_state()
    updates = payload.model_dump(exclude_none=True)
    state.update(updates)
    save_state(state)
    return {"ok": True, "state": state}


@app.get("/api/days/{day}")
def api_get_day(day: int) -> dict[str, Any]:
    if not (1 <= day <= 365):
        raise HTTPException(status_code=400, detail="Day must be 1..365")
    data = load_day(day)
    state = load_state()
    bp = load_blueprint()
    phase = phase_for_day(day, bp)

    duplicate_words: list[str] = []
    in_anki_words: list[str] = []
    if data:
        prior_words, _ = collect_prior_vocab(day)
        anki_prior = fetch_anki_known_words(exclude_day=day)
        anki_all = fetch_anki_known_words(exclude_day=None)
        forbidden = set(prior_words) | anki_prior
        for w in data.get("vocab", []):
            hz = str(w.get("hanzi") or "").strip()
            if not hz:
                continue
            if hz in forbidden:
                duplicate_words.append(hz)
            if hz in anki_all:
                in_anki_words.append(hz)

    return {
        "day": day,
        "exists": data is not None,
        "completed": day in state.get("completed_days", []),
        "phase": phase,
        "lesson": data,
        "duplicate_words": duplicate_words,
        "in_anki_words": in_anki_words,
    }


@app.post("/api/days/{day}/generate")
def api_generate_day(day: int) -> dict[str, Any]:
    lesson = generate_day_lesson(day)
    return {"ok": True, "lesson": lesson}


@app.post("/api/days/{day}/complete")
def api_complete_day(day: int) -> dict[str, Any]:
    state = load_state()
    completed = sorted(set(int(d) for d in state.get("completed_days", [])) | {day})
    state["completed_days"] = completed
    if day >= int(state.get("current_day", 1)) and day < 365:
        state["current_day"] = day + 1
    save_state(state)
    return {"ok": True, "completed_days": completed, "current_day": state["current_day"]}


@app.post("/api/days/generate-batch")
def api_generate_batch(payload: BatchPayload, background_tasks: BackgroundTasks) -> dict[str, Any]:
    start_d = max(1, min(365, payload.start_day))
    end_d = max(start_d, min(365, payload.end_day))
    with BATCH_LOCK:
        if BATCH_JOB["running"]:
            raise HTTPException(status_code=409, detail="A batch generation job is already running.")
        BATCH_JOB.update({
            "running": True,
            "start_day": start_d,
            "end_day": end_d,
            "current_day": start_d,
            "completed": 0,
            "total": end_d - start_d + 1,
            "error": "",
            "cancel": False,
        })

    def runner() -> None:
        try:
            for d in range(start_d, end_d + 1):
                if BATCH_JOB["cancel"]:
                    break
                BATCH_JOB["current_day"] = d
                if not payload.overwrite and day_json_path(d).is_file():
                    BATCH_JOB["completed"] += 1
                    continue
                generate_day_lesson(d)
                BATCH_JOB["completed"] += 1
                time.sleep(0.6)
        except Exception as exc:
            BATCH_JOB["error"] = str(exc)
        finally:
            BATCH_JOB["running"] = False

    background_tasks.add_task(runner)
    return {"ok": True, "job": dict(BATCH_JOB)}


@app.post("/api/days/generate-batch/cancel")
def api_cancel_batch() -> dict[str, Any]:
    BATCH_JOB["cancel"] = True
    return {"ok": True}


@app.get("/api/anki/leeches")
def api_get_leeches() -> dict[str, Any]:
    status = probe_anki()
    leeches = fetch_anki_leeches(limit=12, status=status) if status.get("connected") else []
    latest_story = None
    existing = sorted(LEECHES_DIR.glob("*.json"), reverse=True)
    if existing:
        try:
            latest_story = json.loads(existing[0].read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "anki": status,
        "leeches": leeches,
        "latest_story": latest_story,
    }


@app.post("/api/leech-story")
def api_generate_leech_story(payload: LeechStoryPayload) -> dict[str, Any]:
    words = [w.strip() for w in (payload.words or []) if w.strip()]
    if not words:
        anki_leeches = fetch_anki_leeches(limit=10)
        words = [item["hanzi"] for item in anki_leeches]
    if not words:
        raise HTTPException(
            status_code=400,
            detail="No recent failed cards found in Anki (rated:3:1). Open Anki or enter words manually.",
        )

    state = load_state()
    cur_day = payload.day or int(state.get("current_day", 1))
    known, _ = collect_prior_vocab(cur_day + 1)
    known_str = ", ".join(known[-200:]) if known else "(beginner level)"

    system_inst = (
        "You are an expert Mandarin tutor writing ultra-natural, memorable 100-140 character micro-dialogues "
        "to lock forgotten vocabulary into long-term memory. Return strict JSON only."
    )
    prompt = f"""Write ONE lively, natural Mandarin 2-person micro-dialogue (5-7 short turns, ~100-140 characters total)
that naturally weaves in EVERY SINGLE ONE of these forgotten/leech words:
{', '.join(words)}

Keep all surrounding words simple and accessible (learner level: {state.get('learner_level')}; known vocab sample: {known_str}).
For every turn, include `tokens` splitting each Chinese word/punctuation cleanly, and set `"is_leech": true` on tokens matching any target leech word!

Return ONLY valid JSON:
{{
  "title_zh": "...",
  "title_en": "...",
  "target_words": {json.dumps(words, ensure_ascii=False)},
  "memory_tip": "One punchy 1-sentence tip connecting these words.",
  "sentences": [
    {{
      "speaker": "A",
      "hanzi": "...",
      "pinyin": "...",
      "en": "...",
      "tokens": [
        {{"hanzi": "...", "pinyin": "...", "en": "...", "is_leech": false}}
      ]
    }}
  ]
}}
"""
    parsed, used_model = call_gemini_json(prompt, system_instruction=system_inst, temperature=0.75)
    parsed["model"] = used_model
    parsed["created_at"] = dt.datetime.now().isoformat(timespec="seconds")
    parsed["target_words"] = words

    out_file = LEECHES_DIR / f"{dt.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.json"
    out_file.write_text(json.dumps(parsed, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "story": parsed}


@app.post("/api/anki/sync-day/{day}")
async def api_anki_sync_day(day: int, payload: SyncDayPayload) -> dict[str, Any]:
    lesson = load_day(day)
    if not lesson:
        raise HTTPException(status_code=404, detail=f"Day {day} has not been generated yet.")

    status = probe_anki()
    if not status.get("connected"):
        raise HTTPException(status_code=503, detail=status.get("hint") or "AnkiConnect is not reachable.")

    state = load_state()
    url = status["url"]
    deck = state.get("anki_deck") or "Chinese 365"
    due_limit = int(state.get("due_guard_limit") or 60)
    if not payload.force and int(status.get("deck_due") or 0) > due_limit:
        return {
            "ok": False,
            "blocked_by_guard": True,
            "deck_due": status["deck_due"],
            "due_guard_limit": due_limit,
            "message": f"Anti-burnout guard: {status['deck_due']} due cards in '{deck}' (limit {due_limit}). Review first or force unlock.",
        }

    try:
        anki_invoke("createDeck", {"deck": deck}, url=url)
        ensure_anki_model(url)

        existing_by_hanzi: dict[str, int] = {}
        deck_note_ids = anki_invoke("findNotes", {"query": f'deck:"{deck}"'}, url=url) or []
        if deck_note_ids:
            for ninfo in (anki_invoke("notesInfo", {"notes": deck_note_ids}, url=url, timeout=6.0) or []):
                flds = ninfo.get("fields") or {}
                hz_val = strip_anki_field((flds.get("Hanzi") or {}).get("value", ""))
                if hz_val:
                    existing_by_hanzi[hz_val] = int(ninfo["noteId"])

        day_tag = f"chinese365::day{day:03d}"
        month_tag = f"chinese365::month{int(lesson.get('month', 1)):02d}"
        voice = state.get("voice_primary") or "zh-CN-XiaoxiaoNeural"

        added = 0
        unsuspended = 0
        for w in lesson.get("vocab", []):
            hz = str(w.get("hanzi") or "").strip()
            if not hz:
                continue

            if hz in existing_by_hanzi:
                cards = anki_invoke("findCards", {"query": f"nid:{existing_by_hanzi[hz]}"}, url=url) or []
                if cards:
                    anki_invoke("unsuspend", {"cards": cards}, url=url)
                    unsuspended += len(cards)
                continue

            audio_field = ""
            ex_audio_field = ""
            try:
                mp3_w = await synthesize_tts_mp3(hz, voice=voice)
                fname_w = f"c365_{mp3_w.name}"
                anki_invoke(
                    "storeMediaFile",
                    {"filename": fname_w, "data": base64.b64encode(mp3_w.read_bytes()).decode("ascii")},
                    url=url,
                    timeout=8.0,
                )
                audio_field = f"[sound:{fname_w}]"
            except Exception:
                pass

            ex_zh = str(w.get("example_zh") or "").strip()
            if ex_zh:
                try:
                    mp3_e = await synthesize_tts_mp3(ex_zh, voice=voice)
                    fname_e = f"c365_{mp3_e.name}"
                    anki_invoke(
                        "storeMediaFile",
                        {"filename": fname_e, "data": base64.b64encode(mp3_e.read_bytes()).decode("ascii")},
                        url=url,
                        timeout=8.0,
                    )
                    ex_audio_field = f"[sound:{fname_e}]"
                except Exception:
                    pass

            note = {
                "deckName": deck,
                "modelName": "Chinese365",
                "fields": {
                    "Hanzi": hz,
                    "Day": f"Day {day:03d}",
                    "Pinyin": str(w.get("pinyin") or ""),
                    "Meaning": str(w.get("meaning") or ""),
                    "Component": str(w.get("component_hint") or ""),
                    "Example": ex_zh,
                    "ExamplePinyin": str(w.get("example_pinyin") or ""),
                    "ExampleMeaning": str(w.get("example_en") or ""),
                    "Audio": audio_field,
                    "ExampleAudio": ex_audio_field,
                },
                # Deduped explicitly by exact Hanzi above; allowDuplicate prevents collisions if an older note type has Day as field #0
                "options": {
                    "allowDuplicate": True,
                },
                "tags": ["chinese365", day_tag, month_tag],
            }
            note_id = anki_invoke("addNote", {"note": note}, url=url)
            if note_id:
                existing_by_hanzi[hz] = int(note_id)
            added += 1

        return {
            "ok": True,
            "added": added,
            "unsuspended": unsuspended,
            "deck": deck,
            "day": day,
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Anki sync failed: {exc}")


@app.post("/api/check-output")
def api_check_output(payload: OutputCheckPayload) -> dict[str, Any]:
    lesson = load_day(payload.day)
    prompt_ctx = (lesson or {}).get("output_prompt", {})
    system_inst = "You are a concise, encouraging Mandarin tutor. Return strict JSON only."
    prompt = f"""The learner was given this 2-minute prompt:
{json.dumps(prompt_ctx, ensure_ascii=False)}

Learner's Chinese response:
{payload.response.strip()}

Give crisp, practical feedback in JSON:
{{
  "score": "Great / Good / Needs tweak",
  "corrected_zh": "Natural corrected version in Simplified Chinese",
  "corrected_pinyin": "Pinyin of corrected version",
  "notes": ["1-3 short bullet points explaining any grammar/tone/word choice fixes"],
  "native_upgrade": "How a 19-year-old native speaker in China would casually say it"
}}
"""
    parsed, used_model = call_gemini_json(prompt, system_instruction=system_inst, temperature=0.4)
    return {"ok": True, "feedback": parsed, "model": used_model}


@app.post("/api/blueprint")
def api_save_blueprint(payload: BlueprintPayload) -> dict[str, Any]:
    ensure_dirs()
    raw = payload.raw.strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Blueprint content is empty.")

    BLUEPRINT_MD.write_text(raw, encoding="utf-8")

    # Try to extract a JSON object (either raw JSON or fenced ```json block from Gemini Deep Research)
    extracted: dict[str, Any] = {}
    fenced = re.findall(r"```json\s*(.*?)\s*```", raw, flags=re.S | re.I)
    for block in fenced:
        try:
            obj = json.loads(block)
            if isinstance(obj, dict):
                extracted.update(obj)
            elif isinstance(obj, list):
                extracted["grammar_schedule"] = obj
        except Exception:
            continue

    if not extracted:
        try:
            obj = extract_json_object(raw)
            if isinstance(obj, dict):
                extracted = obj
        except Exception:
            extracted = {"raw_markdown": True, "saved_at": dt.datetime.now().isoformat()}

    extracted["saved_at"] = dt.datetime.now().isoformat(timespec="seconds")
    BLUEPRINT_JSON.write_text(json.dumps(extracted, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "ok": True,
        "parsed_keys": sorted(extracted.keys()),
        "saved_to": str(BLUEPRINT_JSON),
    }


@app.get("/api/tts")
async def api_tts(
    text: str = Query(..., min_length=1, max_length=600),
    voice: str = Query("zh-CN-XiaoxiaoNeural"),
    rate: str = Query("+0%"),
) -> FileResponse:
    mp3 = await synthesize_tts_mp3(text, voice=voice, rate=rate)
    return FileResponse(mp3, media_type="audio/mpeg", headers={"Cache-Control": "public, max-age=31536000"})


@app.get("/api/export/anki")
def api_export_anki():
    day_files = sorted(DAYS_DIR.glob("day-*.json"))
    if not day_files:
        raise HTTPException(status_code=404, detail="No generated days to export yet.")

    if genanki is not None:
        model = genanki.Model(
            1607392319,
            "Chinese365",
            fields=[
                {"name": "Hanzi"}, {"name": "Day"}, {"name": "Pinyin"}, {"name": "Meaning"},
                {"name": "Component"}, {"name": "Example"}, {"name": "ExamplePinyin"}, {"name": "ExampleMeaning"},
            ],
            templates=[
                {
                    "name": "Recognition",
                    "qfmt": '<div class="hanzi">{{Hanzi}}</div><div class="example">{{Example}}</div>',
                    "afmt": (
                        '<div class="hanzi">{{Hanzi}}</div><div class="pinyin">{{Pinyin}}</div>'
                        '<div class="meaning">{{Meaning}}</div><div class="hint">{{Component}}</div>'
                        '<div class="example">{{Example}}<div class="ex-sub">{{ExamplePinyin}} — {{ExampleMeaning}}</div></div>'
                    ),
                }
            ],
            css='.card{font-family:"Source Han Serif SC",serif;background:#0d0e11;color:#e6e6ea;text-align:center;padding:24px;}.hanzi{font-size:52px;}.pinyin{color:#5b9bff;font-size:20px;}.meaning{color:#3bb36a;font-size:18px;}',
        )
        deck = genanki.Deck(2059400110, "Chinese 365")
        for p in day_files:
            d = json.loads(p.read_text(encoding="utf-8"))
            day_num = int(d["day"])
            for w in d.get("vocab", []):
                note = genanki.Note(
                    model=model,
                    fields=[
                        str(w.get("hanzi") or ""),
                        f"Day {day_num:03d}",
                        str(w.get("pinyin") or ""),
                        str(w.get("meaning") or ""),
                        str(w.get("component_hint") or ""),
                        str(w.get("example_zh") or ""),
                        str(w.get("example_pinyin") or ""),
                        str(w.get("example_en") or ""),
                    ],
                    tags=["chinese365", f"chinese365::day{day_num:03d}"],
                )
                deck.add_note(note)
        out_apkg = DATA_DIR / "chinese-365.apkg"
        genanki.Package(deck).write_to_file(str(out_apkg))
        return FileResponse(out_apkg, filename="chinese-365.apkg", media_type="application/octet-stream")

    rows = []
    for p in day_files:
        d = json.loads(p.read_text(encoding="utf-8"))
        day_num = int(d["day"])
        for w in d.get("vocab", []):
            cols = [
                str(w.get("hanzi") or ""),
                f"Day {day_num:03d}",
                str(w.get("pinyin") or ""),
                str(w.get("meaning") or ""),
                str(w.get("example_zh") or ""),
                str(w.get("example_en") or ""),
                f"chinese365 chinese365::day{day_num:03d}",
            ]
            rows.append("\t".join(c.replace("\t", " ").replace("\n", " ") for c in cols))
    return PlainTextResponse("\n".join(rows), media_type="text/tab-separated-values")
