"""Caption rasterising and burn-in.

Captions are drawn with Pillow and composited with ffmpeg's plain `overlay`
filter, so this works on ffmpeg builds without libass or freetype (which is most
Homebrew builds now).

The timeline is cut into slices at every caption boundary and one PNG is drawn
per slice. That keeps the ffmpeg graph to a single extra input no matter how many
captions there are, and it renders overlapping captions correctly.
"""

import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from . import media
from .layout import block_metrics, hex_rgb


class RenderError(RuntimeError):
    pass


def draw_caption(draw, caption, style):
    """Draw one caption onto an existing ImageDraw surface."""
    metrics = block_metrics(draw, caption, style)
    mode = style["mode"]
    outline_w = int(style["outlineWidth"])

    if mode == "box":
        pad = int(style["boxPadding"])
        alpha = int(round(float(style["boxOpacity"]) * 255))
        draw.rounded_rectangle(
            (metrics["left"] - pad, metrics["y"] - pad,
             metrics["left"] + metrics["block_w"] + pad,
             metrics["y"] + metrics["block_h"] + pad),
            radius=int(style["boxRadius"]),
            fill=hex_rgb(style["boxColor"]) + (alpha,),
        )

    anchor = {"center": "ma", "right": "ra", "left": "la"}[metrics["align"]]

    for i, line in enumerate(metrics["lines"]):
        ly = metrics["y"] + i * metrics["line_h"]

        if mode == "outline" and float(style["shadowOpacity"]) > 0:
            offset = int(style["shadowOffset"])
            shadow = hex_rgb(style["shadowColor"]) + (
                int(round(float(style["shadowOpacity"]) * 255)),)
            draw.text((metrics["x"] + offset, ly + offset), line,
                      font=metrics["font"], anchor=anchor, fill=shadow,
                      stroke_width=outline_w, stroke_fill=shadow)

        draw.text((metrics["x"], ly), line, font=metrics["font"], anchor=anchor,
                  fill=hex_rgb(style["textColor"]) + (255,),
                  stroke_width=outline_w if mode == "outline" else 0,
                  stroke_fill=hex_rgb(style["outlineColor"]) + (255,))


def render_frame(captions, style, size):
    """A transparent frame carrying every caption in `captions`."""
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    if captions:
        draw = ImageDraw.Draw(image)
        for caption in captions:
            draw_caption(draw, caption, style)
    return image


def slice_timeline(captions, duration):
    """Cut [0, duration] at every caption boundary.

    Returns [(start, end, [captions active across the whole slice])].
    """
    points = {0.0, float(duration)}
    for caption in captions:
        points.add(max(0.0, float(caption["start"])))
        points.add(min(float(duration), float(caption["end"])))
    ordered = sorted(p for p in points if 0.0 <= p <= duration)

    slices = []
    for start, end in zip(ordered, ordered[1:]):
        if end - start < 1e-6:
            continue
        middle = (start + end) / 2
        active = [c for c in captions
                  if float(c["start"]) <= middle < float(c["end"])]
        slices.append((start, end, active))
    return slices


def build_overlays(project, quiet=False):
    """Write one PNG per distinct slice. Returns [(start, end, path)]."""
    project.overlays.mkdir(parents=True, exist_ok=True)
    for stale in project.overlays.glob("slice_*.png"):
        stale.unlink()

    captions = project.visible_captions()
    duration = float(project.doc["source"]["duration"])
    size = project.size

    cache = {}
    entries = []
    for start, end, active in slice_timeline(captions, duration):
        key = tuple(sorted(c["id"] for c in active))
        path = cache.get(key)
        if path is None:
            path = project.overlays / f"slice_{len(cache):04d}.png"
            render_frame(active, project.style, size).save(path)
            cache[key] = path
        entries.append((start, end, path))

    if not quiet:
        print(f"Rendered {len(cache)} overlay frames over {len(entries)} slices.")
    return entries


def write_concat_list(entries, path):
    lines = ["ffconcat version 1.0"]
    for start, end, png in entries:
        lines.append(f"file '{png.resolve()}'")
        lines.append(f"duration {end - start:.4f}")
    if entries:
        # The concat demuxer needs the final entry repeated to flush its duration.
        lines.append(f"file '{entries[-1][2].resolve()}'")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def burn(project, out_path=None, crf=18, preset="medium", quiet=False):
    """Composite the captions onto the video."""
    media.require("ffmpeg")
    source = project.source_video
    if not source.is_file():
        raise RenderError(f"Source video is missing: {source}")

    out_path = Path(out_path) if out_path else project.output("_captioned.mp4")
    entries = build_overlays(project, quiet=quiet)
    if not entries:
        raise RenderError("No captions to render.")

    list_file = write_concat_list(entries, project.overlays / "timeline.ffconcat")
    fps = project.doc["source"].get("fps") or 30
    width, height = project.size
    audio_codec = project.doc["source"].get("audioCodec")

    graph = (
        f"[1:v]fps={fps},scale={width}:{height},format=rgba[ov];"
        f"[0:v][ov]overlay=0:0:eof_action=pass:format=auto,format=yuv420p[v]"
    )

    audio_args = ["-c:a", "copy"] if audio_codec == "aac" else ["-c:a", "aac", "-b:a", "192k"]

    cmd = ["ffmpeg", "-y", "-v", "error"]
    if not quiet:
        cmd.append("-stats")
    cmd += [
        "-i", str(source),
        "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-filter_complex", graph,
        "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-crf", str(crf), "-preset", preset,
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        *audio_args,
        str(out_path),
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if not quiet and result.stderr:
        print(result.stderr.strip()[-2000:])
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[-2000:]
        raise RenderError(f"ffmpeg failed:\n{detail}")
    return out_path
