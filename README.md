# caption studio

Capture the speech in a video, translate it, and edit the captions — locally.

Built because the usual `ffmpeg -vf subtitles=…` burn-in needs libass, and most
current Homebrew ffmpeg builds ship without it. Captions here are rasterised with
Pillow and composited with the plain `overlay` filter, so it works on any ffmpeg.

```
video ──► capture ──► translate ──► edit ──► render
          whisper      Claude       browser   burned-in mp4
                                              .ass / .srt / .vtt
```

## Install

```bash
cd ~/Desktop/Development/caption-studio && ./setup.sh
```

That creates `.venv`, installs Pillow, and checks the rest. You also need:

```bash
brew install ffmpeg whisper-cpp
```

Check anytime with `./capstudio doctor`.

## Use

Everything in one go — creates a project, transcribes, translates, opens the editor:

```bash
./capstudio run ~/Downloads/clip.mov
```

Or a step at a time:

```bash
./capstudio new ~/Downloads/clip.mov --name myclip
./capstudio capture myclip                 # transcribe (auto-detects language)
./capstudio translate myclip --to en       # translate
./capstudio edit myclip                    # open the editor
./capstudio render myclip                  # burn in
./capstudio export myclip                  # .ass + .srt + .vtt
./capstudio list
```

Each project lives in `projects/<name>/` with a `project.json` holding the
timings, the text, the original transcript, and every style value. That file is
the source of truth — the editor, the renderer and the subtitle exporters all
read from it, and it is plain JSON you can edit by hand.

## The editor

`./capstudio edit <project>` serves a browser editor on `127.0.0.1:8770`.

- **Text** — the table at the bottom. The original transcript sits under each
  line so you can check the translation against it.
- **Position** — drag the caption on the video. That sets an override for that
  caption alone; **shift**-drag moves all of them. Or use the X / Y fields and
  the Top / Middle / Bottom presets.
- **Size** — global in the side panel, per-caption in the table's Size column.
  A blank override inherits the global value.
- **Timing** — the Start / End columns, in seconds.
- **Look** — font, colour, outline or box backing, wrap width, line spacing.
- **Frame** — rotate in 90° steps, and crop by dragging a box over the video
  (`Crop → Adjust`, <kbd>esc</kbd> to finish) or by typing the numbers.
- **Trim** — `Set in` / `Set out` cut the video at the playhead, or type the
  seconds. The ribbon under the scrubber shows what survives.
- **Audio** — mute or re-level the original, and drop in a music bed with its
  own level, looping and fades. The preview mixes both, so you can hear the
  balance before rendering.
- <kbd>space</kbd> play/pause · <kbd>←</kbd><kbd>→</kbd> step 1s ·
  <kbd>⌘S</kbd> save · <kbd>⌘Z</kbd> undo

`Re-run…` re-translates into a different language or re-captures with a
different whisper model. Both run as background jobs with a progress log.

The canvas preview uses the same wrap, anchor and stroke maths as the renderer,
so what you see is what gets burned in. It draws the video frame itself rather
than layering over a `<video>` element — a crop and a rotation have to be
visible in the preview, and only the canvas can show them honestly.

### The transform

Always applied in this order: **trim, then crop, then rotate.**

- `crop` is in source pixels on the *unrotated* frame — the frame you are
  looking at while you drag the box. Rotation happens after, so a 90° turn
  swaps the output's axes.
- Caption **positions** are in output pixels. Changing the frame rescales them
  with it, so a crop never strands a caption outside the picture.
- Caption **times** stay in source seconds. The trim is applied when rendering
  and exporting, so moving it never rewrites the transcript — and the exported
  `.srt` / `.ass` / `.vtt` are shifted to match the trimmed video.
- Crop dimensions are forced even. libx264 refuses odd ones in `yuv420p`, and
  finding that out mid-render helps nobody.

### Audio

One music file per project, copied into the project directory as `music.<ext>`
(the uploaded name is discarded, so an awkward one can't escape the folder).

- The bed is laid against the **output** timeline — it starts where the trim
  starts, not where the source does.
- `Repeat to fill` loops a short track to cover the video; a track longer than
  the video is cut, and a short one without looping is padded with silence
  rather than ending the mix early.
- The mixer runs with `normalize=0`. ffmpeg's `amix` halves every input by
  default, which would quietly duck the narration the moment music was added.
- Levels above 1.0 are honoured in the render but preview at unity — an HTML
  `<audio>` element cannot go past 1.0.
- Muting the original with no music produces a file with no audio track at all,
  which is what "silent" should mean.

## Translation engines

| Engine | Needs | Notes |
|---|---|---|
| `claude` | `claude` CLI, already logged in | Default. Best quality, any target language. Costs tokens. |
| `api` | `ANTHROPIC_API_KEY` | Same prompt, direct to the Messages API. |
| `whisper` | whisper-cpp | Offline and free, **English only**, noticeably rougher. |
| `none` | — | Keeps the transcript untranslated. |

Pick one with `--engine`; the default is the best available. Captions are sent in
batches of 40 with the surrounding lines for context, and the original always
stays in the `source` field so nothing is lost.

## Whisper models

`tiny` · `base` · `small` · `medium` (default) · `large`

Weights download on first use into `~/.cache/whisper` and are shared with any
other whisper.cpp on the machine. `medium` is a good balance; `large` is
noticeably better on accents and noisy audio.

## How rendering works

The timeline is cut at every caption boundary and one transparent PNG is drawn
per slice, then fed to ffmpeg as a single concat input:

```
[1:v]fps=…,scale=…,format=rgba[ov];[0:v][ov]overlay=0:0[v]
```

One extra input and one overlay no matter how many captions there are, which
keeps long videos workable and renders overlapping captions correctly. Verified
frame-accurate at caption boundaries.

`.ass` is exported for Premiere / CapCut / VLC and preserves position and
per-caption size; `.srt` and `.vtt` are the plain versions for uploads.

## Layout

```
captionstudio/
  cli.py          command line
  project.py      the project document
  transcribe.py   whisper.cpp — audio in, timed segments out
  translate.py    translation engines
  layout.py       wrap + font resolution   ← mirrored in web/editor.js
  renderer.py     Pillow rasterising + ffmpeg compositing
  subtitles.py    .ass / .srt / .vtt
  server.py       editor server + background jobs
  media.py        ffmpeg / ffprobe
web/              the editor (no build step, no dependencies)
projects/         one directory per video (gitignored)
```

`layout.wrap()` in Python and `wrap()` in `web/editor.js` must stay identical —
that is what keeps the preview honest. Same for `renderer.draw_caption()` and
`drawCaption()`.
