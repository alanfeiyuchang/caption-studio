"""Command line interface."""

import argparse
import shutil
import sys
import webbrowser

from . import config, media, renderer, server, subtitles, transcribe, translate
from .project import Project, list_projects


def cmd_new(args):
    project = Project.create(args.video, name=args.name,
                             target_lang=args.to, copy_video=args.copy)
    info = project.doc["source"]
    print(f"Created '{project.doc['name']}' in {project.dir}")
    print(f"  {info['width']}x{info['height']} · {info['fps']} fps · {info['duration']:.1f}s"
          f" · audio: {'yes' if info['hasAudio'] else 'no'}")
    return project


def cmd_capture(args):
    project = Project.load(args.project)
    result = transcribe.capture(project, model=args.model, language=args.language,
                                max_len=args.max_len)
    print(f"Captured {len(result['segments'])} segments "
          f"({config.language_name(result['language'])}) → {project.file}")
    return project


def cmd_translate(args):
    project = Project.load(args.project)
    translate.translate_project(project, target_lang=args.to, engine=args.engine)
    return project


def cmd_render(args):
    project = Project.load(args.project)
    out = renderer.burn(project, out_path=args.out, crf=args.crf, preset=args.preset)
    print(f"wrote {out}")
    return project


def cmd_export(args):
    project = Project.load(args.project)
    for path in subtitles.write_all(project):
        print(f"wrote {path}")
    return project


def cmd_edit(args):
    project = Project.load(args.project)
    if not args.no_open:
        webbrowser.open(f"http://127.0.0.1:{args.port}")
    server.serve(project, port=args.port)


def cmd_list(args):
    projects = list_projects()
    if not projects:
        print("No projects yet. Create one with:  capstudio run <video>")
        return
    width = max(len(p["name"]) for p in projects)
    for p in projects:
        langs = f"{p['source'] or '?'}→{p['target'] or '?'}"
        print(f"  {p['name']:<{width}}  {p['duration']:>6.1f}s  "
              f"{p['captions']:>4} captions  {langs}")


def cmd_run(args):
    project = Project.create(args.video, name=args.name, target_lang=args.to,
                             copy_video=args.copy)
    print(f"Created '{project.doc['name']}' in {project.dir}")
    transcribe.capture(project, model=args.model, language=args.language)
    print(f"Captured {len(project.captions)} segments "
          f"({config.language_name(project.doc['language']['source'])}).")
    if args.engine != "none":
        translate.translate_project(project, target_lang=args.to, engine=args.engine)
    subtitles.write_all(project)
    if args.no_edit:
        print(f"Done. Edit it with:  capstudio edit {project.doc['name']}")
        return project
    if not args.no_open:
        webbrowser.open(f"http://127.0.0.1:{args.port}")
    server.serve(project, port=args.port)


def cmd_doctor(args):
    print("caption-studio environment\n")
    rows = [
        ("ffmpeg", shutil.which("ffmpeg")),
        ("ffprobe", shutil.which("ffprobe")),
        ("whisper-cli", shutil.which("whisper-cli")),
        ("claude CLI", shutil.which("claude")),
    ]
    for name, found in rows:
        print(f"  {'✓' if found else '✗'} {name:<12} {found or 'not found'}")

    try:
        import PIL
        print(f"  ✓ {'Pillow':<12} {PIL.__version__}")
    except ImportError:
        print(f"  ✗ {'Pillow':<12} not installed  (pip install Pillow)")

    print(f"\n  libass in ffmpeg: {'yes' if media.has_libass() else 'no'}"
          f"  (not required — captions are composited with Pillow)")
    print(f"  translation engines: {', '.join(translate.available_engines())}")

    cached = [name for name in config.WHISPER_MODELS
              if transcribe.model_path(name).is_file()]
    print(f"  whisper models cached: {', '.join(cached) if cached else 'none'}"
          f"  ({config.MODEL_DIR})")

    missing = [n for n, f in rows[:3] if not f]
    if missing:
        print("\nInstall what's missing:")
        if "ffmpeg" in missing or "ffprobe" in missing:
            print("  brew install ffmpeg")
        if "whisper-cli" in missing:
            print("  brew install whisper-cpp")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="capstudio",
        description="Capture speech from a video, translate it, and edit the captions.")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_model_opts(p):
        p.add_argument("--model", default=config.DEFAULT_MODEL,
                       choices=list(config.WHISPER_MODELS),
                       help="whisper model (default: %(default)s)")
        p.add_argument("--language", default="auto",
                       help="source language code, or 'auto' (default: %(default)s)")

    p = sub.add_parser("run", help="create, capture, translate and open the editor")
    p.add_argument("video")
    p.add_argument("--name")
    p.add_argument("--to", default=config.DEFAULT_TARGET_LANG, help="target language code")
    p.add_argument("--engine", default=None, choices=list(translate.ENGINES),
                   help="translation engine (default: best available)")
    p.add_argument("--copy", action="store_true", help="copy the video into the project")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--no-edit", action="store_true", help="stop before opening the editor")
    p.add_argument("--no-open", action="store_true", help="don't open a browser")
    add_model_opts(p)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("new", help="create a project from a video")
    p.add_argument("video")
    p.add_argument("--name")
    p.add_argument("--to", default=config.DEFAULT_TARGET_LANG)
    p.add_argument("--copy", action="store_true")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("capture", help="transcribe the audio")
    p.add_argument("project")
    p.add_argument("--max-len", type=int, default=0,
                   help="max characters per segment (0 = whisper's own segmenting)")
    add_model_opts(p)
    p.set_defaults(func=cmd_capture)

    p = sub.add_parser("translate", help="translate the captions")
    p.add_argument("project")
    p.add_argument("--to", default=None, help="target language code")
    p.add_argument("--engine", default=None, choices=list(translate.ENGINES))
    p.set_defaults(func=cmd_translate)

    p = sub.add_parser("edit", help="open the caption editor")
    p.add_argument("project")
    p.add_argument("--port", type=int, default=8770)
    p.add_argument("--no-open", action="store_true")
    p.set_defaults(func=cmd_edit)

    p = sub.add_parser("render", help="burn the captions into the video")
    p.add_argument("project")
    p.add_argument("--out", default=None)
    p.add_argument("--crf", type=int, default=18)
    p.add_argument("--preset", default="medium")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("export", help="write .ass, .srt and .vtt")
    p.add_argument("project")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("list", help="list projects")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("doctor", help="check dependencies")
    p.set_defaults(func=cmd_doctor)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        print("\ninterrupted")
        return 130
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
