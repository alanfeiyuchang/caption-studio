"""Paths, model registry and defaults."""

from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
APP_ROOT = PKG_ROOT.parent
WEB_ROOT = APP_ROOT / "web"
PROJECTS_ROOT = APP_ROOT / "projects"

# Shared with any other whisper.cpp usage on this machine.
MODEL_DIR = Path.home() / ".cache" / "whisper"
MODEL_BASE_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"

# name -> (filename, approx download size)
WHISPER_MODELS = {
    "tiny": ("ggml-tiny.bin", "75 MB"),
    "base": ("ggml-base.bin", "142 MB"),
    "small": ("ggml-small.bin", "466 MB"),
    "medium": ("ggml-medium.bin", "1.5 GB"),
    "large": ("ggml-large-v3.bin", "3.1 GB"),
}
DEFAULT_MODEL = "medium"

DEFAULT_TARGET_LANG = "en"

LANGUAGE_NAMES = {
    "en": "English", "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
    "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "ru": "Russian", "ar": "Arabic", "hi": "Hindi",
    "id": "Indonesian", "th": "Thai", "vi": "Vietnamese", "tr": "Turkish",
    "nl": "Dutch", "pl": "Polish", "sv": "Swedish", "uk": "Ukrainian",
}


def language_name(code):
    return LANGUAGE_NAMES.get((code or "").lower(), code or "unknown")


def default_style(width, height):
    """Style scaled to the video so defaults look right at any resolution."""
    size = max(16, round(height * 0.057))
    return {
        "fontFamily": "Arial",
        "bold": True,
        "italic": False,
        "fontSize": size,
        "textColor": "#FFFFFF",
        "mode": "outline",              # outline | box | none
        "outlineColor": "#000000",
        "outlineWidth": max(1, round(size / 15)),
        "shadowColor": "#000000",
        "shadowOpacity": 0.55,
        "shadowOffset": max(1, round(size / 22)),
        "boxColor": "#000000",
        "boxOpacity": 0.6,
        "boxPadding": round(size / 3),
        "boxRadius": round(size / 4),
        "x": round(width / 2),
        "y": round(height * 0.045),
        "align": "center",
        "maxCharsPerLine": 40,
        "lineSpacing": 1.2,
        "letterSpacing": 0,
    }
