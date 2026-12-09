"""Live design: a small web server that only this Mac can reach, so the owner and the assistant can iterate on a
design in one browser tab. The owner clicks notes onto the design; the assistant reads them at once (`gately live
wait`), publishes three variants (`gately live publish`), and the page shows them; the owner picks one.

This is gately's only network code, and it is local only:
- binds 127.0.0.1 on a random port; nothing outside this Mac can connect
- every request must carry a secret token that changes every session, and a Host of 127.0.0.1 or localhost
  (stops other websites reaching it through DNS tricks)
- serves only files inside the run's artifacts folder, with a policy that forbids pages loading anything from the
  internet; accepts only small JSON notes; makes no outgoing connections
- cannot approve anything: approvals stay a native dialog only a person can click
"""
import fcntl
import html
import http.server
import json
import mimetypes
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import GatelyError
from .store import atomic_write, home, now

HOST = "127.0.0.1"
IDLE_SECONDS = 90 * 60
MAX_BODY = 64 * 1024
PAGE_CSP = ("default-src 'none'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
            "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-src 'self'; media-src 'self' data: blob:")
FILE_CSP = ("default-src 'none'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
            "script-src 'self' 'unsafe-inline'; media-src 'self' data: blob:; frame-ancestors 'self'")
MAIN = Path(__file__).resolve().parent.parent / "gately_main.py"


def folder(run_dir):
    path = Path(run_dir) / "live"
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def _lock(run_dir):
    with open(folder(run_dir) / ".lock", "a+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def _jsonl(path):
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _append(run_dir, name, entry):
    with _lock(run_dir):
        with open(folder(run_dir) / name, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _status(run_dir):
    path = folder(run_dir) / "status.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _set_status(run_dir, ids, value):
    with _lock(run_dir):
        path = folder(run_dir) / "status.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        for i in ids:
            data[i] = value
        atomic_write(path, json.dumps(data))


def info(run_dir):
    return _info_at(folder(run_dir) / "server.json")


def _info_at(path):
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    try:
        os.kill(data["pid"], 0)
    except (OSError, KeyError):
        return None
    return data


def url(data):
    return f"http://{HOST}:{data['port']}/t/{data['token']}/"


# ------------------------------------------------------------------ state shown on the page
def state(run_dir):
    run_dir = Path(run_dir)
    run_state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    steps = run_state["workflow"]["steps"]
    i = run_state.get("index", 0)
    step = steps[i]["id"] if 0 <= i < len(steps) else None
    status = _status(run_dir)
    inbox = _jsonl(folder(run_dir) / "inbox.jsonl")
    for entry in inbox:
        entry["status"] = status.get(entry["id"], "sent")
    mockup = run_dir / "artifacts" / "mockup.html"
    rounds = json.loads((folder(run_dir) / "rounds.json").read_text(encoding="utf-8")) if (folder(run_dir) / "rounds.json").is_file() else []
    messages = _jsonl(folder(run_dir) / "messages.jsonl")
    working = any(e["status"] == "seen" for e in inbox)
    return {"run": run_state["id"], "request": run_state["request"], "step": step, "status": run_state["status"],
            "mockup": "files/mockup.html" if mockup.is_file() else None,
            "mockup_version": int(mockup.stat().st_mtime * 1000) if mockup.is_file() else 0,
            "inbox": inbox, "rounds": rounds, "messages": messages, "working": working,
            "open": run_state["status"] == "active" and step is not None}


# ------------------------------------------------------------------ the server
class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


class _Base(http.server.BaseHTTPRequestHandler):
    """What both local servers share: the Host and secret-link check, small JSON bodies, safe response headers."""
    server_version = "gately"
    sys_version = ""
    token = ""

    def log_message(self, *args):
        pass

    def _route(self):
        port = self.server.server_address[1]
        if self.headers.get("Host", "") not in (f"{HOST}:{port}", f"localhost:{port}"):
            return None
        prefix = f"/t/{self.token}/"
        path = self.path.split("?", 1)[0]
        if len(path) < len(prefix) or not secrets.compare_digest(path[:len(prefix)], prefix):
            return None
        return path[len(prefix):]

    def _send(self, code, body, kind="application/json", csp=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if csp:
            self.send_header("Content-Security-Policy", csp)
        self.end_headers()
        self.wfile.write(data)

    def _json(self):
        """The posted JSON object, or None when the post is not small JSON."""
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY or "application/json" not in self.headers.get("Content-Type", ""):
            return None
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            return None
        return body if isinstance(body, dict) else None


def _handler(run_dir, token, touch):
    run_dir = Path(run_dir)
    artifacts = (run_dir / "artifacts").resolve()

    class Handler(_Base):
        def do_GET(self):
            route = self._route()
            if route is None:
                return self._send(404, b"not found", "text/plain")
            touch()
            if route in ("", "index.html"):
                return self._send(200, page(), "text/html; charset=utf-8", PAGE_CSP)
            if route == "state":
                return self._send(200, json.dumps(state(run_dir)))
            if route.startswith("files/"):
                target = (artifacts / route[6:]).resolve()
                if artifacts not in target.parents or not target.is_file():
                    return self._send(404, b"not found", "text/plain")
                kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                if kind.startswith("text/"):
                    kind += "; charset=utf-8"
                policy = PAGE_CSP if target.name.startswith("review-") and target.suffix == ".html" else FILE_CSP
                return self._send(200, target.read_bytes(), kind, policy)
            return self._send(404, b"not found", "text/plain")

        def do_POST(self):
            route = self._route()
            if route is None or route not in ("note", "pick", "done", "message", "decision"):
                return self._send(404, b"not found", "text/plain")
            touch()
            body = self._json()
            if body is None:
                return self._send(400, b'{"error":"bad request"}')
            entry = _clean(route, body)
            if entry is None:
                return self._send(400, b'{"error":"bad note"}')
            _append(run_dir, "inbox.jsonl", entry)
            return self._send(200, json.dumps({"ok": True, "id": entry["id"]}))

    Handler.token = token
    return Handler


def _clean(kind, body):
    if not isinstance(body, dict):
        return None
    if kind == "decision":
        if body.get("gately_review") != 1 or body.get("decision") not in ("approve", "sendback"):
            return None
        return {"id": f"d{secrets.token_hex(3)}", "kind": "decision", "at": now(), "text": "",
                "decision": body["decision"], "review": body}
    text = " ".join(str(body.get("text") or "").split())[:1500]
    entry = {"id": f"{kind[0]}{secrets.token_hex(3)}", "kind": kind, "at": now(), "text": text}
    if kind in ("note", "message"):
        if not text:
            return None
        if kind == "note":
            num = lambda v: round(float(v), 3) if isinstance(v, (int, float)) else None  # noqa: E731
            entry.update(type=body.get("type") if body.get("type") in ("like", "dislike", "change") else "change",
                         options=bool(body.get("options")), fx=num(body.get("fx")), fy=num(body.get("fy")),
                         selector=str(body.get("selector") or "")[:300] or None,
                         element_text=str(body.get("element_text") or "")[:160],
                         target=str(body.get("target") or "mockup")[:60])
    if kind == "pick":
        if not isinstance(body.get("round"), int) or not re.fullmatch(r"[a-z]", str(body.get("key") or "")):
            return None
        entry.update(round=body["round"], key=body["key"])
    return entry


def serve(run_dir, token, port=0, ready=None):
    """Run the server (blocking). Writes server.json once it listens."""
    last = [time.monotonic()]
    server = _Server((HOST, port), _handler(run_dir, token, lambda: last.__setitem__(0, time.monotonic())))
    data = {"pid": os.getpid(), "port": server.server_address[1], "token": token, "started_at": now()}
    atomic_write(folder(run_dir) / "server.json", json.dumps(data))
    if ready:
        ready(data)

    def watchdog():
        while True:
            time.sleep(5)
            if time.monotonic() - last[0] > IDLE_SECONDS or not (Path(run_dir) / "state.json").is_file():
                server.shutdown()
                return
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()


def start(run_dir):
    """Start the server for a run in the background (or return the one already running)."""
    running = info(run_dir)
    if running:
        return running
    token = secrets.token_urlsafe(24)
    log = open(folder(run_dir) / "server.log", "ab")
    # One argument, so a secret that starts with "-" (about 1 time in 64) is not read as an option.
    subprocess.Popen([sys.executable, "-I", "-B", str(MAIN), "live", "_serve", f"--run-dir={run_dir}", f"--token={token}"],
                     stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        running = info(run_dir)
        if running and running.get("token") == token:
            return running
        time.sleep(0.1)
    raise GatelyError("the live server did not start; see " + str(folder(run_dir) / "server.log"))


def stop(run_dir):
    running = info(run_dir)
    if not running:
        return False
    try:
        os.kill(running["pid"], signal.SIGTERM)
    except OSError:
        pass
    (folder(run_dir) / "server.json").unlink(missing_ok=True)
    return True


# ------------------------------------------------------------------ the first visit (welcome page)
def welcome_folder():
    path = home() / "welcome"
    path.mkdir(parents=True, exist_ok=True)
    return path


def welcome_info():
    return _info_at(welcome_folder() / "server.json")


def welcome_url(data):
    return f"http://{HOST}:{data['port']}/t/{data['token']}/"


def _welcome_handler(token, touch):
    from . import profile, welcome

    class Handler(_Base):
        def do_GET(self):
            route = self._route()
            if route is None:
                return self._send(404, b"not found", "text/plain")
            touch()
            if route in ("", "index.html"):
                return self._send(200, welcome.page(), "text/html; charset=utf-8", PAGE_CSP)
            if route == "state":
                return self._send(200, json.dumps(welcome.state()))
            if route == "taste":
                return self._send(200, welcome.taste_page(), "text/html; charset=utf-8", PAGE_CSP)
            if route == "taste/state":
                return self._send(200, json.dumps(welcome.taste_state()))
            if route == "guides":
                from . import guides
                return self._send(200, guides.page(), "text/html; charset=utf-8", PAGE_CSP)
            if route.startswith("practice/"):
                return self._practice_file(route[len("practice/"):])
            return self._send(404, b"not found", "text/plain")

        def _practice_file(self, name):
            from . import practice
            base = practice.folder().resolve()
            target = (base / name).resolve()
            if (base not in target.parents or not target.is_file() or target.suffix not in (".html", ".css", ".js", ".png")
                    or not (base / practice.MARKER).is_file()):
                return self._send(404, b"not found", "text/plain")
            kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if kind.startswith("text/"):
                kind += "; charset=utf-8"
            return self._send(200, target.read_bytes(), kind, FILE_CSP)

        def do_POST(self):
            route = self._route()
            if route not in ("answers", "project", "feedback", "taste"):
                return self._send(404, b"not found", "text/plain")
            touch()
            body = self._json()
            if body is None:
                return self._send(400, b'{"error":"bad request"}')
            if route == "answers":
                return self._send(200, json.dumps(welcome.save_answers(body)))
            if route == "taste":
                try:
                    return self._send(200, json.dumps(welcome.taste_action(body)))
                except GatelyError as error:
                    return self._send(400, json.dumps({"error": str(error)}))
            if route == "project":
                try:
                    made = welcome.make_project(str(body.get("name") or ""))
                except GatelyError as error:
                    return self._send(400, json.dumps({"error": str(error)}))
                return self._send(200, json.dumps({"path": str(made)}))
            return self._send(200, json.dumps({"ok": True, "saved": welcome.save_feedback(body)}))

    Handler.token = token
    return Handler


def serve_welcome(token, port=0, ready=None):
    """Run the first visit's server (blocking). Writes server.json once it listens."""
    last = [time.monotonic()]
    server = _Server((HOST, port), _welcome_handler(token, lambda: last.__setitem__(0, time.monotonic())))
    data = {"pid": os.getpid(), "port": server.server_address[1], "token": token, "started_at": now()}
    atomic_write(welcome_folder() / "server.json", json.dumps(data))
    if ready:
        ready(data)

    def watchdog():
        while True:
            time.sleep(5)
            if time.monotonic() - last[0] > IDLE_SECONDS:
                server.shutdown()
                return
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()


def start_welcome():
    """Start the first visit's server in the background (or return the one already running)."""
    running = welcome_info()
    if running:
        return running
    token = secrets.token_urlsafe(24)
    log = open(welcome_folder() / "server.log", "ab")
    subprocess.Popen([sys.executable, "-I", "-B", str(MAIN), "live", "_welcome", f"--token={token}"],
                     stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        running = welcome_info()
        if running and running.get("token") == token:
            return running
        time.sleep(0.1)
    raise GatelyError("the welcome page did not start; see " + str(welcome_folder() / "server.log"))


def stop_welcome():
    running = welcome_info()
    if not running:
        return False
    try:
        os.kill(running["pid"], signal.SIGTERM)
    except OSError:
        pass
    (welcome_folder() / "server.json").unlink(missing_ok=True)
    return True


# ------------------------------------------------------------------ what the assistant uses
def wait(run_dir, timeout):
    """Return feedback the assistant has not seen yet, waiting up to timeout seconds for some."""
    deadline = time.monotonic() + timeout
    while True:
        status = _status(run_dir)
        fresh = [e for e in _jsonl(folder(run_dir) / "inbox.jsonl") if e["id"] not in status and e["kind"] != "decision"]
        if fresh:
            _set_status(run_dir, [e["id"] for e in fresh], "seen")
            return fresh
        if time.monotonic() >= deadline:
            return []
        time.sleep(1)


def wait_decision(run_dir, timeout):
    """The owner's decision from a review page, waiting up to timeout seconds."""
    deadline = time.monotonic() + timeout
    while True:
        status = _status(run_dir)
        fresh = [e for e in _jsonl(folder(run_dir) / "inbox.jsonl") if e["kind"] == "decision" and e["id"] not in status]
        if fresh:
            _set_status(run_dir, [e["id"] for e in fresh], "done")
            return fresh[-1]
        if time.monotonic() >= deadline:
            return None
        time.sleep(1)


def say(run_dir, text, done_ids=()):
    if done_ids:
        _set_status(run_dir, list(done_ids), "done")
    if text:
        _append(run_dir, "messages.jsonl", {"at": now(), "text": " ".join(text.split())[:1500]})


def publish(run_dir, round_no, labels, text=None):
    base = Path(run_dir) / "artifacts" / "live" / f"round-{round_no}"
    variants = []
    for key, label in labels:
        if not re.fullmatch(r"[a-z]", key):
            raise GatelyError("variant keys are single letters: a, b, c")
        page_file = base / f"{key}.html"
        if not page_file.is_file():
            raise GatelyError(f"write {page_file} first")
        body = page_file.read_text(encoding="utf-8", errors="replace")
        if re.search(r"(?i)(src|href)\s*=\s*[\"']https?://|url\(\s*[\"']?https?://", body):
            raise GatelyError(f"{page_file.name} loads something from the internet; make it self-contained")
        variants.append({"key": key, "label": " ".join(label.split())[:160],
                         "path": f"files/live/round-{round_no}/{key}.html"})
    if len(variants) < 2:
        raise GatelyError("publish at least two variants")
    with _lock(run_dir):
        path = folder(run_dir) / "rounds.json"
        rounds = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        rounds = [r for r in rounds if r["round"] != round_no] + [
            {"round": round_no, "variants": variants, "at": now(), "text": " ".join((text or "").split())[:300]}]
        atomic_write(path, json.dumps(rounds))
    return variants


def describe(entry):
    if entry["kind"] == "note":
        where = entry.get("element_text") or entry.get("selector") or "the page"
        pos = (f", {round(entry['fx'] * 100)}% across and {round(entry['fy'] * 100)}% down"
               if entry.get("fx") is not None and entry.get("fy") is not None else "")
        wants = " WANTS 3 OPTIONS." if entry.get("options") else ""
        return f"{entry['id']} [{entry['type']}] on {entry.get('target')}: {entry['text']} (at {where[:60]!r}{pos}).{wants}"
    if entry["kind"] == "pick":
        return f"{entry['id']} PICKED round {entry['round']} variant {entry['key']}" + (f": {entry['text']}" if entry["text"] else "")
    if entry["kind"] == "done":
        return f"{entry['id']} DONE: the owner is happy with the design" + (f" ({entry['text']})" if entry["text"] else "")
    return f"{entry['id']} MESSAGE: {entry['text']}"


def page():
    import base64
    data = Path(__file__).resolve().parent / "data"
    fonts = "".join(
        f"@font-face{{font-family:'gately-ui';font-weight:{w};src:url(data:font/woff2;base64,"
        f"{base64.b64encode((data / 'fonts' / f'poppins-{w}-latin.woff2').read_bytes()).decode()}) format('woff2')}}"
        for w in (400, 500, 600))
    return (data / "live.html").read_text(encoding="utf-8").replace("/*FONTS*/", fonts)
