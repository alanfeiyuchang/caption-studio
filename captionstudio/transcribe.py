"""Speech capture: extract audio, run whisper.cpp, return timed segments."""

import json
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import config, media

WHISPER_BIN = "whisper-cli"


class TranscribeError(RuntimeError):
    pass


def require_whisper():
    if not shutil.which(WHISPER_BIN):
        raise TranscribeError(
            f"`{WHISPER_BIN}` not found on PATH. Install it with:  brew install whisper-cpp")
    return WHISPER_BIN


def model_path(name):
    if name not in config.WHISPER_MODELS:
        raise TranscribeError(
            f"Unknown model '{name}'. Choose from: {', '.join(config.WHISPER_MODELS)}")
    filename, _ = config.WHISPER_MODELS[name]
    return config.MODEL_DIR / filename


def ensure_model(name, quiet=False):
    """Download the ggml weights on first use."""
    path = model_path(name)
    if path.is_file() and path.stat().st_size > 1_000_000:
        return path

    filename, size = config.WHISPER_MODELS[name]
    url = f"{config.MODEL_BASE_URL}/{filename}"
    config.MODEL_DIR.mkdir(parents=True, exist_ok=True)
    if not quiet:
        print(f"Downloading whisper '{name}' model ({size}) to {path} …", flush=True)

    partial = path.with_suffix(".part")

    # Redrawing with \r only makes sense on a terminal; elsewhere (job logs,
    # piped output) report every 10% instead so it stays readable.
    interactive = sys.stdout.isatty()
    last = [-1]

    def progress(block, block_size, total):
        if quiet or total <= 0:
            return
        done = min(block * block_size, total)
        pct = done * 100 / total
        if interactive:
            sys.stdout.write(f"\r  {pct:5.1f}%  {done / 1e6:.0f}/{total / 1e6:.0f} MB")
            sys.stdout.flush()
        elif int(pct // 10) > last[0]:
            last[0] = int(pct // 10)
            print(f"  {pct:.0f}%  {done / 1e6:.0f}/{total / 1e6:.0f} MB", flush=True)

    try:
        urllib.request.urlretrieve(url, partial, reporthook=progress)
    except Exception as exc:
        partial.unlink(missing_ok=True)
        raise TranscribeError(f"Could not download model: {exc}") from exc
    if not quiet and interactive:
        sys.stdout.write("\n")
    partial.replace(path)
    return path


def transcribe(audio, model="medium", language="auto", max_len=0,
               translate_to_english=False, threads=None, quiet=False):
    """Run whisper.cpp and return {'language': str, 'segments': [...]}"""
    require_whisper()
    weights = ensure_model(model, quiet=quiet)
    audio = Path(audio)
    out_stem = audio.with_suffix("")

    cmd = [
        WHISPER_BIN,
        "-m", str(weights),
        "-f", str(audio),
        "-l", language or "auto",
        "-oj", "-of", str(out_stem),
        "-ml", str(int(max_len)),
    ]
    if max_len:
        cmd.append("--split-on-word")
    if translate_to_english:
        cmd.append("-tr")
    if threads:
        cmd += ["-t", str(int(threads))]

    result = subprocess.run(cmd, capture_output=True, text=True)
    json_file = Path(f"{out_stem}.json")
    if result.returncode != 0 or not json_file.is_file():
        raise TranscribeError(
            f"whisper failed (exit {result.returncode}):\n{result.stderr.strip()[-2000:]}")

    with open(json_file, encoding="utf-8") as fh:
        data = json.load(fh)

    segments = []
    for item in data.get("transcription", []):
        text = item.get("text", "").strip()
        if not text or text.startswith("[") and text.endswith("]"):
            continue  # whisper marks non-speech like [BLANK_AUDIO]
        offsets = item.get("offsets", {})
        segments.append({
            "start": offsets.get("from", 0) / 1000.0,
            "end": offsets.get("to", 0) / 1000.0,
            "text": text,
        })

    detected = (data.get("result") or {}).get("language") or language
    return {"language": detected, "segments": segments}


def capture(project, model="medium", language="auto", max_len=0, quiet=False):
    """Extract audio from the project's video and transcribe it in place."""
    if not project.doc["source"].get("hasAudio", True):
        raise TranscribeError("This video has no audio track — nothing to capture.")

    if not quiet:
        print(f"Extracting audio from {project.source_video.name} …", flush=True)
    media.extract_audio(project.source_video, project.audio)

    if not quiet:
        print(f"Transcribing with whisper '{model}' …", flush=True)
    result = transcribe(project.audio, model=model, language=language,
                        max_len=max_len, quiet=quiet)

    project.doc["language"]["source"] = result["language"]
    project.set_captions([
        {"start": s["start"], "end": s["end"], "text": s["text"], "source": s["text"]}
        for s in result["segments"]
    ])
    project.save()
    return result
