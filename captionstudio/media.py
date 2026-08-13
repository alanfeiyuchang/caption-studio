"""ffmpeg / ffprobe wrappers."""

import json
import shutil
import subprocess
from fractions import Fraction


class MediaError(RuntimeError):
    pass


def require(binary):
    if not shutil.which(binary):
        raise MediaError(
            f"`{binary}` not found on PATH. Install it with:  brew install ffmpeg")
    return binary


def probe(path):
    """Video dimensions, fps, duration and whether there is an audio track."""
    require("ffprobe")
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True)
    if out.returncode != 0:
        raise MediaError(f"ffprobe failed on {path}:\n{out.stderr.strip()}")
    data = json.loads(out.stdout)

    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    if video is None:
        raise MediaError(f"No video stream in {path}")

    fps = 30.0
    raw = video.get("r_frame_rate", "0/0")
    try:
        value = float(Fraction(raw))
        if value > 0:
            fps = value
    except (ZeroDivisionError, ValueError):
        pass

    duration = float(data["format"].get("duration") or video.get("duration") or 0)

    return {
        "width": int(video["width"]),
        "height": int(video["height"]),
        "fps": round(fps, 3),
        "duration": round(duration, 3),
        "has_audio": audio is not None,
        "video_codec": video.get("codec_name"),
        "audio_codec": audio.get("codec_name") if audio else None,
    }


def extract_audio(src, dest):
    """16 kHz mono PCM — what whisper.cpp expects."""
    require("ffmpeg")
    dest.parent.mkdir(parents=True, exist_ok=True)
    out = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src),
         "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dest)],
        capture_output=True, text=True)
    if out.returncode != 0:
        raise MediaError(f"Audio extraction failed:\n{out.stderr.strip()}")
    return dest


def has_libass():
    """The `subtitles` filter needs libass; plenty of ffmpeg builds lack it."""
    if not shutil.which("ffmpeg"):
        return False
    out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                         capture_output=True, text=True)
    return any(line.split()[1:2] == ["subtitles"]
               for line in out.stdout.splitlines() if line.strip())
