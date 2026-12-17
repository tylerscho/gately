"""The gately desktop app, when it runs. It writes ~/.gately/app.json (its process id, port and token) and listens on
127.0.0.1 for questions. Anything that is not a clean answer from that app means "ask in the next window"."""
import http.client
import json
import re
import socket
import sys
import threading

from . import GatelyError, live, store, system

FILE = "app.json"
TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
GRACE = 60  # seconds a confirmation may take beyond the dialog's own limit
GAVE_UP = {"button": "Cancel", "gave_up": True, "text": ""}


def info():
    """What the app wrote about itself, or None when the file is missing or not in the exact shape."""
    try:
        data = json.loads((store.home() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid, port, token = data.get("pid"), data.get("port"), data.get("token")
    if (type(pid) is int and pid > 0 and type(port) is int and 0 < port < 65536 and isinstance(token, str)
            and TOKEN.match(token)):
        return data
    return None


def _call(data, method, path, body=None, timeout=2):
    """(status, text) from the app. A connection never uses a proxy. Raises OSError or HTTPException on failure."""
    conn = http.client.HTTPConnection("127.0.0.1", data["port"], timeout=timeout)
    try:
        headers = {"Authorization": f"Bearer {data['token']}"}
        if body is not None:
            body = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        return response.status, response.read(1_000_000).decode("utf-8", "replace")
    finally:
        conn.close()


def running():
    """info() when its process is alive and the port answers as gately's app, else None."""
    data = info()
    if not data or not system.alive(data["pid"]):
        return None
    try:
        status, text = _call(data, "GET", "/ping")
        answer = json.loads(text)
    except (OSError, http.client.HTTPException, ValueError):
        return None
    return data if status == 200 and isinstance(answer, dict) and answer.get("app") == "gately" else None


def _no_repeats(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("repeated key")
    return dict(pairs)


def confirm(title, text, label, seconds):
    """The app's answer (a dict, {} when it is not one clean JSON object), None when the next window should ask, or
    a give-up answer when the app did not answer in time."""
    data = running()
    if not data:
        return None
    ask = {"title": title, "text": text, "mode": "two", "label": label, "seconds": seconds}
    try:
        status, body = _call(data, "POST", "/confirm", ask, timeout=seconds + GRACE)
    except socket.timeout:
        return dict(GAVE_UP)
    except (OSError, http.client.HTTPException):
        return None
    if status != 200:
        return None
    try:
        answer = json.loads(body, object_pairs_hook=_no_repeats)
    except ValueError:
        return {}
    return answer if isinstance(answer, dict) else {}


def waiting():
    """The approvals that wait for the owner right now, oldest first: an open ask with a page and no answer yet, on a
    run that waits for the owner (not one that was aborted or moved on)."""
    from .engine import ASK_FILE, ASK_RESULT, _asking, _read_json  # engine imports gates, which imports this file

    found = []
    for marker_path in (store.home() / "projects").glob(f"*/runs/*/{ASK_FILE}"):
        folder = marker_path.parent
        marker, state = _read_json(marker_path), _read_json(folder / "state.json")
        if not (marker and state and marker.get("link") and _asking(marker)) or state.get("status") not in ("waiting", "stopped"):
            continue
        if _read_json(folder / ASK_RESULT).get("step") == marker.get("step"):
            continue
        opened = marker.get("opened", marker.get("started_ts"))
        if isinstance(opened, bool) or not isinstance(opened, (int, float)):
            continue  # the app reads this as a number
        found.append({"run": folder.name, "link": marker["link"], "opened": opened,
                      "text": f"{state.get('project_name')}: {state.get('request')}"[:120]})
    return sorted(found, key=lambda item: item["opened"])


def watch(interval=2.0, out=sys.stdout, stop=None):
    """One JSON line of what waits, now and again each time it changes, until stop is set."""
    stop = stop or threading.Event()
    last = None
    while not stop.is_set():
        now = waiting()
        if now != last:
            out.write(json.dumps({"waiting": now}) + "\n")
            out.flush()
            last = now
        stop.wait(interval)


PAGES = {"welcome": "", "taste": "taste", "guides": "guides"}


def page(name):
    """The address of one of gately's pages, started when it is not running."""
    if name not in PAGES:
        raise GatelyError(f"no page called {name}; the pages are {', '.join(PAGES)}")
    return live.welcome_url(live.start_welcome()) + PAGES[name]
