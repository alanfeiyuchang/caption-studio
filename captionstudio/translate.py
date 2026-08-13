"""Translation engines.

claude  — shells out to the Claude Code CLI, so it uses the login you already
          have. No API key to manage. Best quality, costs tokens.
api     — Anthropic Messages API directly, if ANTHROPIC_API_KEY is set.
whisper — whisper.cpp's own translate task. Offline and free, English only,
          noticeably rougher.
none    — copy the source text through untouched.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request

from . import config

ENGINES = ("claude", "api", "whisper", "none")
BATCH_SIZE = 40
API_MODEL = "claude-sonnet-5"
CLI_MODEL = "sonnet"


class TranslateError(RuntimeError):
    pass


def available_engines():
    out = ["none"]
    if shutil.which("claude"):
        out.append("claude")
    if os.environ.get("ANTHROPIC_API_KEY"):
        out.append("api")
    if shutil.which("whisper-cli"):
        out.append("whisper")
    return out


def pick_engine(requested=None):
    available = available_engines()
    if requested:
        if requested not in ENGINES:
            raise TranslateError(
                f"Unknown engine '{requested}'. Choose from: {', '.join(ENGINES)}")
        if requested not in available:
            raise TranslateError(
                f"Engine '{requested}' is not available here. Available: {', '.join(available)}")
        return requested
    for preferred in ("claude", "api", "whisper"):
        if preferred in available:
            return preferred
    return "none"


# --------------------------------------------------------------------------
# prompt

def _prompt(lines, source_lang, target_lang):
    source = config.language_name(source_lang) if source_lang else "the source language"
    target = config.language_name(target_lang)
    numbered = "\n".join(f"{i + 1}. {line}" for i, line in enumerate(lines))
    return f"""You are translating subtitles for a short video from {source} into {target}.

Rules:
- Translate each numbered line separately and return exactly {len(lines)} translations.
- These are spoken subtitles: keep them natural, colloquial and short enough to read
  on screen. Match the speaker's register rather than translating word for word.
- Lines are consecutive moments in one continuous piece of speech, so use the
  surrounding lines for context, but do not merge, split, reorder or drop any line.
- If a line is filler, a false start, or untranslatable noise, give the closest
  natural equivalent rather than leaving it empty.
- Do not add notes, quotes, numbering or commentary.

Return ONLY a JSON array of exactly {len(lines)} strings, in order.

Lines to translate:
{numbered}"""


def _extract_array(text, expected):
    """Pull the JSON array out of a model response."""
    fenced = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list) and len(parsed) == expected:
            return [str(item).strip() for item in parsed]
    raise TranslateError(
        f"Could not read {expected} translations from the model response:\n{text[:500]}")


# --------------------------------------------------------------------------
# engines

def _via_claude_cli(lines, source_lang, target_lang):
    # Run from an empty directory so the CLI does not pull in a surrounding
    # repo's CLAUDE.md or tooling as context.
    with tempfile.TemporaryDirectory() as workdir:
        result = subprocess.run(
            ["claude", "-p", "--output-format", "json", "--model", CLI_MODEL],
            input=_prompt(lines, source_lang, target_lang),
            capture_output=True, text=True, cwd=workdir, timeout=900)
    if result.returncode != 0:
        raise TranslateError(f"claude CLI failed:\n{result.stderr.strip()[:800]}")
    try:
        envelope = json.loads(result.stdout)
    except json.JSONDecodeError:
        return _extract_array(result.stdout, len(lines))
    if envelope.get("is_error"):
        raise TranslateError(f"claude CLI returned an error: {envelope.get('result')}")
    return _extract_array(str(envelope.get("result", "")), len(lines))


def _via_api(lines, source_lang, target_lang):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise TranslateError("ANTHROPIC_API_KEY is not set.")
    base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
    body = json.dumps({
        "model": API_MODEL,
        "max_tokens": 8000,
        "messages": [{"role": "user", "content": _prompt(lines, source_lang, target_lang)}],
    }).encode()
    request = urllib.request.Request(
        f"{base}/v1/messages", data=body,
        headers={"content-type": "application/json",
                 "x-api-key": key,
                 "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise TranslateError(f"Anthropic API error {exc.code}: {exc.read()[:400]}") from exc
    text = "".join(block.get("text", "") for block in payload.get("content", []))
    return _extract_array(text, len(lines))


def _via_whisper(project, target_lang):
    from . import transcribe
    if target_lang != "en":
        raise TranslateError(
            "The whisper engine can only translate into English. "
            "Use --engine claude for other languages.")
    result = transcribe.transcribe(project.audio, model=project.doc.get("model", "medium"),
                                   language=project.doc["language"].get("source") or "auto",
                                   translate_to_english=True)
    return result["segments"]


# --------------------------------------------------------------------------

def translate_lines(lines, source_lang, target_lang, engine, progress=None):
    """Translate a list of strings, preserving order and count."""
    if engine == "none" or not lines:
        return list(lines)

    out = []
    for start in range(0, len(lines), BATCH_SIZE):
        batch = lines[start:start + BATCH_SIZE]
        if progress:
            progress(start, len(lines))
        if engine == "claude":
            out.extend(_via_claude_cli(batch, source_lang, target_lang))
        elif engine == "api":
            out.extend(_via_api(batch, source_lang, target_lang))
        else:
            raise TranslateError(f"Engine '{engine}' does not translate line lists.")
    if progress:
        progress(len(lines), len(lines))
    return out


def translate_project(project, target_lang=None, engine=None, quiet=False):
    """Translate every caption in place. The original stays in `source`."""
    captions = project.captions
    if not captions:
        raise TranslateError("Nothing to translate — run `capstudio capture` first.")

    target = target_lang or project.doc["language"].get("target") or config.DEFAULT_TARGET_LANG
    source = project.doc["language"].get("source")
    engine = pick_engine(engine)
    project.doc["language"]["target"] = target

    if engine == "none":
        if not quiet:
            print("No translation engine available — leaving captions as captured.")
        project.save()
        return {"engine": engine, "count": 0}

    if engine == "whisper":
        segments = _via_whisper(project, target)
        # whisper re-segments when translating, so realign onto existing timings.
        for caption in captions:
            middle = (caption["start"] + caption["end"]) / 2
            match = next((s for s in segments if s["start"] <= middle < s["end"]), None)
            if match:
                caption["text"] = match["text"].strip()
        project.save()
        if not quiet:
            print(f"Translated {len(captions)} captions with whisper.")
        return {"engine": engine, "count": len(captions)}

    originals = [c.get("source") or c.get("text", "") for c in captions]

    def report(done, total):
        if not quiet:
            print(f"  translating {done}/{total} …", flush=True)

    translated = translate_lines(originals, source, target, engine, progress=report)

    for caption, original, new in zip(captions, originals, translated):
        caption["source"] = original
        caption["text"] = new.strip()

    project.save()
    if not quiet:
        print(f"Translated {len(captions)} captions into "
              f"{config.language_name(target)} via {engine}.")
    return {"engine": engine, "count": len(captions)}
