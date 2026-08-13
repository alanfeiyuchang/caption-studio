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
        return self.doc["source"]["width"], self.doc["source"]["height"]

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
        return cls(path, doc)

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
