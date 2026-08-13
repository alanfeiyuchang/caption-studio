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
- <kbd>space</kbd> play/pause · <kbd>←</kbd><kbd>→</kbd> step 1s ·
  <kbd>⌘S</kbd> save · <kbd>⌘Z</kbd> undo

`Re-run…` re-translates into a different language or re-captures with a
different whisper model. Both run as background jobs with a progress log.

The canvas preview uses the same wrap, anchor and stroke maths as the renderer,
so what you see is what gets burned in.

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
