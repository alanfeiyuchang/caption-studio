"""The project document: one directory per video, one project.json inside it."""

import json
import re
import shutil
from pathlib import Path

from . import config, media

SCHEMA_VERSION = 1


class ProjectError(RuntimeError):
    pass


def slugify(name):
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(name)).strip("-.")
    return slug.lower() or "project"


class Project:
    def __init__(self, path, doc):
        self.dir = Path(path)
        self.doc = doc

    # -- locations -------------------------------------------------------
    @property
    def file(self):
        return self.dir / "project.json"

    @property
    def audio(self):
        return self.dir / "audio.wav"

    @property
    def overlays(self):
        return self.dir / "overlays"

    @property
    def source_video(self):
        raw = self.doc["source"]["path"]
        path = Path(raw)
        return path if path.is_absolute() else (self.dir / path).resolve()

    def output(self, suffix):
        return self.dir / f"{self.doc['name']}{suffix}"

    # -- shortcuts -------------------------------------------------------
    @property
    def style(self):
        return self.doc["style"]

    @property
    def captions(self):
        return self.doc["captions"]

    @property
    def size(self):
        """The source frame, before any transform."""
        return self.doc["source"]["width"], self.doc["source"]["height"]

    # -- transform -------------------------------------------------------
    #
    # trim → crop → rotate, in that order, everywhere. Caption *positions* are
    # in output pixels (what you see and what gets burned in); caption *times*
    # stay in source seconds, so nudging the trim never rewrites the transcript.

    @property
    def transform(self):
        """Filled in lazily so projects made before this existed still load."""
        current = self.doc.get("transform")
        if not current:
            current = config.default_transform(*self.size)
            self.doc["transform"] = current
        return current

    @property
    def crop(self):
        """Crop rect in source pixels, clamped to the frame and made even.

        Odd widths break yuv420p chroma siting, and libx264 refuses them
        outright — cheaper to round here than to fail three minutes into a burn.
        """
        width, height = self.size
        box = self.transform.get("crop") or {}
        x = max(0, min(int(box.get("x", 0)), width - 2))
        y = max(0, min(int(box.get("y", 0)), height - 2))
        w = max(2, min(int(box.get("w", width)), width - x))
        h = max(2, min(int(box.get("h", height)), height - y))
        return x - x % 2, y - y % 2, w - w % 2, h - h % 2

    @property
    def rotate(self):
        try:
            return int(self.transform.get("rotate", 0)) % 360 // 90 * 90
        except (TypeError, ValueError):
            return 0

    @property
    def output_size(self):
        """The frame captions are positioned in: cropped, then rotated."""
        _, _, w, h = self.crop
        return (h, w) if self.rotate % 180 else (w, h)

    @property
    def trim(self):
        """(start, end) in source seconds, clamped to the source duration."""
        duration = float(self.doc["source"]["duration"])
        window = self.transform.get("trim") or {}
        start = max(0.0, float(window.get("start") or 0.0))
        end = window.get("end")
        end = duration if end in (None, "") else min(float(end), duration)
        return start, max(start + 0.05, end)

    @property
    def output_duration(self):
        start, end = self.trim
        return end - start

    # -- audio -----------------------------------------------------------

    @property
    def audio_settings(self):
        """Lazily filled, like `transform`, so older projects still load."""
        current = self.doc.get("audio")
        if not current:
            current = config.default_audio()
            self.doc["audio"] = current
        return current

    @property
    def original_volume(self):
        try:
            return max(0.0, min(4.0, float(self.audio_settings.get("originalVolume", 1.0))))
        except (TypeError, ValueError):
            return 1.0

    @property
    def music(self):
        """The music settings, or None when there's no usable file on disk."""
        track = self.audio_settings.get("music")
        if not track or not track.get("file"):
            return None
        return track if self.music_file.is_file() else None

    @property
    def music_file(self):
        track = self.audio_settings.get("music") or {}
        return self.dir / str(track.get("file") or "")

    def output_captions(self):
        """Visible captions in output time: shifted by the trim, clipped to it.

        A caption straddling a trim edge is kept and truncated rather than
        dropped — the words are still spoken in the part you kept.
        """
        start, end = self.trim
        out = []
        for caption in self.visible_captions():
            first = max(float(caption["start"]), start)
            last = min(float(caption["end"]), end)
            if last - first <= 1e-3:
                continue
            out.append({**caption, "start": first - start, "end": last - start})
        return out

    # -- persistence -----------------------------------------------------
    def save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.doc, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        tmp.replace(self.file)
        return self.file

    @classmethod
    def load(cls, name_or_path):
        path = resolve_dir(name_or_path)
        file = path / "project.json"
        if not file.is_file():
            raise ProjectError(f"No project.json in {path}")
        with open(file, encoding="utf-8") as fh:
            doc = json.load(fh)
        project = cls(path, doc)
        # Fill in anything a project made by an older version is missing, so
        # everything downstream — the editor included — sees a complete document.
        project.transform
        project.audio_settings
        return project

    @classmethod
    def create(cls, video, name=None, target_lang=None, copy_video=False):
        video = Path(video).expanduser().resolve()
        if not video.is_file():
            raise ProjectError(f"Video not found: {video}")

        info = media.probe(video)
        name = slugify(name or video.stem)
        path = config.PROJECTS_ROOT / name
        if (path / "project.json").exists():
            raise ProjectError(
                f"Project '{name}' already exists at {path}. "
                f"Pass --name to pick a different one.")
        path.mkdir(parents=True, exist_ok=True)

        stored = video
        if copy_video:
            stored = path / f"source{video.suffix}"
            shutil.copy2(video, stored)

        doc = {
            "version": SCHEMA_VERSION,
            "name": name,
            "source": {
                "path": str(stored),
                "width": info["width"],
                "height": info["height"],
                "fps": info["fps"],
                "duration": info["duration"],
                "hasAudio": info["has_audio"],
                "audioCodec": info["audio_codec"],
            },
            "language": {"source": None, "target": target_lang or config.DEFAULT_TARGET_LANG},
            "transform": config.default_transform(info["width"], info["height"]),
            "audio": config.default_audio(),
            "style": config.default_style(info["width"], info["height"]),
            "captions": [],
        }
        project = cls(path, doc)
        project.save()
        return project

    # -- captions --------------------------------------------------------
    def set_captions(self, segments):
        """segments: [{start, end, text, source?}] — ids assigned here."""
        self.doc["captions"] = [
            {
                "id": i + 1,
                "start": round(float(s["start"]), 3),
                "end": round(float(s["end"]), 3),
                "text": s.get("text", "").strip(),
                "source": s.get("source", "").strip(),
            }
            for i, s in enumerate(segments)
        ]

    def visible_captions(self):
        return [c for c in self.doc["captions"] if c.get("text", "").strip()]


def resolve_dir(name_or_path):
    """Accept a project name, a project directory, or a path to project.json."""
    candidate = Path(name_or_path).expanduser()
    if candidate.name == "project.json":
        return candidate.parent.resolve()
    if (candidate / "project.json").is_file():
        return candidate.resolve()
    named = config.PROJECTS_ROOT / slugify(name_or_path)
    if (named / "project.json").is_file():
        return named
    raise ProjectError(f"No project called '{name_or_path}'. Try:  capstudio list")


def list_projects():
    if not config.PROJECTS_ROOT.is_dir():
        return []
    out = []
    for path in sorted(config.PROJECTS_ROOT.iterdir()):
        file = path / "project.json"
        if not file.is_file():
            continue
        try:
            with open(file, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        out.append({
            "name": doc.get("name", path.name),
            "dir": path,
            "captions": len(doc.get("captions", [])),
            "source": (doc.get("language") or {}).get("source"),
            "target": (doc.get("language") or {}).get("target"),
            "duration": (doc.get("source") or {}).get("duration", 0),
        })
    return out
