"""Local editor server.

Serves the editor, streams the source video, saves the project, and runs
capture / translate / render as background jobs the browser can poll.
Binds to localhost only; nothing leaves the machine except translation calls.
"""

import io
import json
import mimetypes
import re
import threading
import traceback
import uuid
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, layout, renderer, subtitles, transcribe, translate
from .project import Project

CHUNK = 262144


class Jobs:
    """Background tasks with a captured log the editor can poll."""

    def __init__(self):
        self._jobs = {}
        self._lock = threading.Lock()

    def start(self, label, fn):
        job_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._jobs[job_id] = {"id": job_id, "label": label,
                                  "state": "running", "log": "", "error": None}

        def run():
            buffer = io.StringIO()
            try:
                with redirect_stdout(buffer):
                    fn()
                state, error = "done", None
            except Exception as exc:
                state = "failed"
                error = f"{type(exc).__name__}: {exc}"
                buffer.write("\n" + traceback.format_exc())
            with self._lock:
                self._jobs[job_id].update(state=state, error=error,
                                          log=buffer.getvalue()[-8000:])

        threading.Thread(target=run, daemon=True).start()
        return job_id

    def get(self, job_id):
        with self._lock:
            return dict(self._jobs.get(job_id) or {})


def make_handler(project, jobs):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "caption-studio"

        def log_message(self, fmt, *args):
            pass

        # -- helpers ---------------------------------------------------
        def send_bytes(self, code, body=b"", ctype="text/plain; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body and self.command != "HEAD":
                self.wfile.write(body)

        def send_json(self, payload, code=200):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_bytes(code, body, "application/json; charset=utf-8")

        def read_json(self):
            length = int(self.headers.get("Content-Length", 0))
            if not length:
                return {}
            return json.loads(self.rfile.read(length))

        # -- GET -------------------------------------------------------
        def do_GET(self):
            path = self.path.split("?")[0]
            try:
                if path in ("/", "/index.html"):
                    return self.send_static(config.WEB_ROOT / "editor.html")
                if path == "/video":
                    return self.serve_video()
                if path == "/api/project":
                    return self.send_json(project.doc)
                if path == "/api/fonts":
                    return self.send_json({"families": layout.families()})
                if path == "/api/engines":
                    return self.send_json({
                        "engines": translate.available_engines(),
                        "models": list(config.WHISPER_MODELS),
                        "languages": config.LANGUAGE_NAMES,
                    })
                if path.startswith("/api/job/"):
                    job = jobs.get(path.rsplit("/", 1)[-1])
                    return self.send_json(job or {"state": "unknown"},
                                          200 if job else 404)
                candidate = (config.WEB_ROOT / path.lstrip("/")).resolve()
                if str(candidate).startswith(str(config.WEB_ROOT)) and candidate.is_file():
                    return self.send_static(candidate)
                return self.send_bytes(404, b"not found")
            except Exception as exc:
                return self.send_bytes(500, f"{type(exc).__name__}: {exc}".encode())

        def send_static(self, path):
            ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self.send_bytes(200, path.read_bytes(), ctype)

        def serve_video(self):
            src = project.source_video
            if not src.is_file():
                return self.send_bytes(404, b"source video not found")
            size = src.stat().st_size
            start, end, code = 0, size - 1, 200
            match = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            if match:
                if match.group(1):
                    start = min(int(match.group(1)), size - 1)
                if match.group(2):
                    end = min(int(match.group(2)), size - 1)
                code = 206
            length = max(0, end - start + 1)

            self.send_response(code)
            self.send_header("Content-Type",
                             mimetypes.guess_type(str(src))[0] or "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()

            with open(src, "rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    data = fh.read(min(CHUNK, remaining))
                    if not data:
                        break
                    try:
                        self.wfile.write(data)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    remaining -= len(data)

        # -- POST ------------------------------------------------------
        def do_POST(self):
            path = self.path.split("?")[0]
            try:
                payload = self.read_json()
            except json.JSONDecodeError as exc:
                return self.send_bytes(400, f"bad json: {exc}".encode())

            try:
                if path == "/api/save":
                    return self.handle_save(payload)
                if path == "/api/export":
                    written = subtitles.write_all(project)
                    return self.send_json({"files": [p.name for p in written]})
                if path == "/api/render":
                    job = jobs.start("render", lambda: print(
                        f"wrote {renderer.burn(project, quiet=True).name}"))
                    return self.send_json({"job": job})
                if path == "/api/translate":
                    engine = payload.get("engine") or None
                    target = payload.get("target") or None
                    job = jobs.start("translate", lambda: translate.translate_project(
                        project, target_lang=target, engine=engine))
                    return self.send_json({"job": job})
                if path == "/api/capture":
                    model = payload.get("model") or config.DEFAULT_MODEL
                    language = payload.get("language") or "auto"
                    job = jobs.start("capture", lambda: transcribe.capture(
                        project, model=model, language=language))
                    return self.send_json({"job": job})
                return self.send_bytes(404, b"not found")
            except Exception as exc:
                return self.send_bytes(500, f"{type(exc).__name__}: {exc}".encode())

        def handle_save(self, payload):
            if not isinstance(payload, dict) or "captions" not in payload:
                return self.send_bytes(400, b"expected a project document")
            project.doc["style"] = payload.get("style", project.doc["style"])
            project.doc["captions"] = payload["captions"]
            if "language" in payload:
                project.doc["language"] = payload["language"]
            project.save()
            return self.send_json({"saved": str(project.file),
                                   "captions": len(project.captions)})

    return Handler


def serve(project, port=8770, host="127.0.0.1"):
    jobs = Jobs()
    handler = make_handler(project, jobs)
    try:
        httpd = ThreadingHTTPServer((host, port), handler)
    except OSError as exc:
        raise RuntimeError(f"Could not bind {host}:{port} — {exc}\n"
                           f"Pick another with:  capstudio edit {project.doc['name']} --port 8899")
    url = f"http://{host}:{port}"
    print(f"Editing '{project.doc['name']}'  →  {url}")
    print("Ctrl-C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
