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

    # Output time and output pixels: the overlay has to match the frame the
    # transform produces, not the frame that came off the camera.
    captions = project.output_captions()
    duration = project.output_duration
    size = project.output_size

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


def source_chain(project):
    """The crop/rotate filters applied to the source before the overlay lands.

    Trim is *not* here — it's done with input seeking on the ffmpeg command, so
    the audio is cut by exactly the same amount without a second filter.
    """
    filters = []
    x, y, w, h = project.crop
    if (x, y, w, h) != (0, 0, *project.size):
        filters.append(f"crop={w}:{h}:{x}:{y}")

    # transpose=1 is 90° clockwise, transpose=2 is 90° counter-clockwise. The
    # editor's canvas preview rotates the same way; change one, change both.
    rotate = project.rotate
    if rotate == 90:
        filters.append("transpose=1")
    elif rotate == 180:
        filters.append("transpose=1,transpose=1")
    elif rotate == 270:
        filters.append("transpose=2")

    filters.append("setsar=1")
    return ",".join(filters)


def audio_plan(project, trimmed):
    """Work out the audio inputs, filters and mapping.

    Four shapes, in rising order of work: leave it alone, re-level the original,
    music only (original muted or absent), or the two mixed together.

    Returns (input_args, filter_chunks, map_arg, codec_args).
    """
    has_original = bool(project.doc["source"].get("hasAudio"))
    volume = project.original_volume
    music = project.music
    duration = project.output_duration
    keeps_original = has_original and volume > 0.001

    # Nothing to do — hand the stream through untouched, which is both faster
    # and lossless. A trim still forces a re-encode; a mid-GOP cut would
    # desync a copied stream.
    if not music and abs(volume - 1.0) < 1e-3:
        codec = (["-c:a", "aac", "-b:a", "192k"] if trimmed
                 else (["-c:a", "copy"] if project.doc["source"].get("audioCodec") == "aac"
                       else ["-c:a", "aac", "-b:a", "192k"]))
        return [], [], "0:a?", codec

    if not has_original and not music:
        return [], [], None, []

    inputs, chunks, sources = [], [], []

    if keeps_original:
        chunks.append(f"[0:a]volume={volume:.4f}[a0]")
        sources.append("[a0]")

    if music:
        # Looping is an input option, so the decoder repeats the file rather
        # than the filter graph holding the whole thing in memory.
        if music.get("loop", True):
            inputs += ["-stream_loop", "-1"]
        inputs += ["-t", f"{duration:.3f}", "-i", str(project.music_file)]

        index = 2  # 0 = video, 1 = the caption overlay concat
        gain = max(0.0, min(4.0, float(music.get("volume", 0.25))))
        fade_in = max(0.0, float(music.get("fadeIn", 0) or 0))
        fade_out = max(0.0, float(music.get("fadeOut", 0) or 0))

        # apad before atrim so a track shorter than the video is padded with
        # silence rather than ending the mix early; fades go after, so their
        # timings are measured against the final length.
        steps = [f"volume={gain:.4f}", "apad", f"atrim=0:{duration:.3f}"]
        if fade_in > 0:
            steps.append(f"afade=t=in:st=0:d={min(fade_in, duration):.3f}")
        if fade_out > 0 and duration > fade_out:
            steps.append(f"afade=t=out:st={duration - fade_out:.3f}:d={fade_out:.3f}")
        steps.append("asetpts=N/SR/TB")
        chunks.append(f"[{index}:a]{','.join(steps)}[a1]")
        sources.append("[a1]")

    if not sources:
        return inputs, [], None, []

    if len(sources) == 1:
        # One source: relabel it rather than running a pointless mixer.
        chunks[-1] = chunks[-1].rsplit("[", 1)[0] + "[aout]"
    else:
        # normalize=0 matters — amix halves every input by default, which would
        # quietly duck the narration the moment music is added.
        chunks.append(f"{''.join(sources)}amix=inputs=2:duration=longest:normalize=0[aout]")

    return inputs, chunks, "[aout]", ["-c:a", "aac", "-b:a", "192k"]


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
    width, height = project.output_size
    audio_codec = project.doc["source"].get("audioCodec")
    start, _ = project.trim
    duration = project.output_duration

    # Cropping re-encodes the picture anyway, but a trim that starts mid-GOP
    # would desync a copied audio stream, so re-encode audio whenever we cut.
    trimmed = start > 1e-3 or duration < float(project.doc["source"]["duration"]) - 1e-3
    music_inputs, audio_chunks, audio_map, audio_args = audio_plan(project, trimmed)

    graph = ";".join([
        f"[0:v]{source_chain(project)}[base]",
        f"[1:v]fps={fps},scale={width}:{height},format=rgba[ov]",
        f"[base][ov]overlay=0:0:eof_action=pass:format=auto,format=yuv420p[v]",
        *audio_chunks,
    ])

    cmd = ["ffmpeg", "-y", "-v", "error"]
    if not quiet:
        cmd.append("-stats")
    # -ss before -i seeks accurately and cheaply, and resets output timestamps
    # to zero — which is exactly the timeline the overlays were built on.
    cmd += ["-ss", f"{start:.3f}", "-t", f"{duration:.3f}"]
    cmd += [
        "-i", str(source),
        "-f", "concat", "-safe", "0", "-i", str(list_file),
        *music_inputs,
        "-filter_complex", graph,
        "-map", "[v]",
    ]
    if audio_map:
        cmd += ["-map", audio_map]
    cmd += [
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
