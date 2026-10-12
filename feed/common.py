"""Shared pieces for the daily feed and the Telegram reply poller. Stdlib only.

Site-specific paths (board files, coordinator tab, model) live in a private config file,
~/.config/thought-router/daily-feed.json, never in this public repo.
"""
import fnmatch
import glob
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

CFG_DIR = os.path.expanduser("~/.config/thought-router")
CONFIG_F = os.path.join(CFG_DIR, "daily-feed.json")
BASE = os.path.expanduser(os.environ.get("THOUGHT_ROUTER_HOME", "~/.local/share/thought-router"))
FEED_HOME = os.path.join(BASE, "feed")
TG_HOME = os.path.join(BASE, "telegram")   # second thought-route home: Telegram replies only

DEFAULTS = {
    "boards_glob": "",                 # e.g. /path/to/runs/lanes-*/BOARD.md
    "lane_prompts_glob": "",           # e.g. /path/to/runs/lanes-*/PROMPT-*.md (today's topics)
    "thesis_globs": [],                # newest existing file wins
    "coordinator_tab": "loop-keeper",
    "model": "sonnet",
    "boundary_path": "~/agent-handoff",  # provides handoff.boundary.scan; missing = fail closed
    "fallback_queries": ["agent memory for coding agents", "founder early sales calls", "YC startup school talk"],
    "thesis_keywords": ["agent memory", "coding agents", "retrieval", "context engineering"],
    "max_chars": 900,
    "screenshots_dir": "",             # where photos sent to the bot are saved; empty = photos are refused with a hint
    "work_lanes": ["ea-*", "hunt-*", "showcase-*", "fclive-*", "pilot-*", "ingame*", "repro*", "demo-video", "ticket-*"],
}
CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
DASHES = str.maketrans({"—": ", ", "–": "-"})


def config(path=CONFIG_F):
    c = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            c.update(json.load(f))
    except OSError:
        pass
    return c


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def append_jsonl(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def clean(text):
    """One line, no control chars, no em dashes."""
    return " ".join(CTRL.sub(" ", str(text or "")).translate(DASHES).split())


# ---- work boundary -------------------------------------------------------------------------
_scan = None


def scanner(cfg):
    """Return scan(text) -> list of reasons. If the boundary module is missing, everything is
    treated as work-side (fail closed), so nothing from the boards reaches Telegram in clear."""
    global _scan
    if _scan is None:
        p = os.path.expanduser(cfg.get("boundary_path") or "")
        try:
            if p and p not in sys.path:
                sys.path.insert(0, p)
            from handoff.boundary import scan  # noqa: E402
            _scan = scan
        except Exception:
            _scan = lambda text: ["boundary module missing"]  # noqa: E731
    return _scan


# ---- boards --------------------------------------------------------------------------------
LINE = re.compile(r"^\s*((?:\d{4}-\d{2}-\d{2}[T ])?\d{1,2}:\d{2}(?::\d{2})?Z?)\s*\|\s*([^|]+?)\s*\|\s*(PROGRESS|DONE|NEEDS-DIAR|NEEDS|BLOCKED)\s*\|\s*(.*?)\s*(?:\|\s*(.*))?$")


def parse_line(line):
    m = LINE.match(line)
    if not m:
        return None
    return {"time": m.group(1), "lane": m.group(2).strip(), "status": m.group(3),
            "what": m.group(4).strip(), "where": (m.group(5) or "").strip()}


def board_files(cfg):
    g = cfg.get("boards_glob")
    return sorted(glob.glob(os.path.expanduser(g))) if g else []


def new_board_lines(files, offsets):
    """Lines appended since the stored byte offsets. Returns (entries, new_offsets).
    A file that shrank (rewritten) is read from the start."""
    out, new = [], dict(offsets)
    for f in files:
        try:
            size = os.path.getsize(f)
            start = offsets.get(f, 0)
            if start > size:
                start = 0
            with open(f, "rb") as fh:
                fh.seek(start)
                data = fh.read()
            # only consume complete lines
            cut = data.rfind(b"\n") + 1
            for raw in data[:cut].decode("utf-8", "replace").splitlines():
                e = parse_line(raw)
                if e:
                    e["file"] = f
                    out.append(e)
            new[f] = start + cut
        except OSError:
            continue
    return out, new


def all_board_lines(files):
    entries, _ = new_board_lines(files, {})
    return entries


def open_asks(files, resolved, limit=3):
    """Most recent NEEDS-DIAR lines (newest first) that Diar has not marked done (reply "done N")."""
    entries = all_board_lines(files)
    asks = []
    for e in entries:
        if e["status"] not in ("NEEDS-DIAR", "NEEDS"):
            continue
        key = ask_key(e)
        if key in resolved:
            continue
        asks.append(e)
    asks.reverse()
    seen, out = set(), []
    for e in asks:
        k = ask_key(e)
        if k not in seen:
            seen.add(k)
            out.append(e)
        if len(out) >= limit:
            break
    return out


def ask_key(e):
    return "%s|%s" % (e["lane"], e["what"][:80])


# Reasons that only say the employer or a tool name came up. In a personal lane they do not make a
# line work content (e.g. "the form claims a deployment there"); anything else does.
WEAK = {"the word EA", "EA Slack tool"}
# Bare work identifiers the boundary module does not catch: 6-digit ticket numbers, 7-digit changelists.
STRONG_EXTRA = re.compile(r"\b20\d{4}\b|\b9\d{6}\b")


def is_work(e, scan, cfg=None):
    lane = e.get("lane", "")
    pats = (cfg or {}).get("work_lanes", DEFAULTS["work_lanes"])
    if any(fnmatch.fnmatch(lane.lower(), p.lower()) for p in pats) or scan(lane):
        return True
    text = " ".join((e.get("what", ""), e.get("where", "")))
    if STRONG_EXTRA.search(text):
        return True
    return bool(set(scan(text)) - WEAK)


def split_by_boundary(entries, scan, cfg=None):
    personal, work = [], []
    for e in entries:
        (work if is_work(e, scan, cfg) else personal).append(e)
    return personal, work


# ---- herdr ---------------------------------------------------------------------------------
def herdr_json(*args):
    r = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError("herdr %s failed: %s" % (" ".join(args[:2]), (r.stderr or r.stdout).strip()[:200]))
    return json.loads(r.stdout)["result"]


# ---- telegram (outbound only, own chat only) ---------------------------------------------
def _read(name):
    try:
        return open(os.path.join(CFG_DIR, name)).read().strip()
    except OSError:
        return ""


def chat_id():
    return _read("telegram-chat-id")


def tg_api(method, data=None, timeout=70):
    tok = _read("telegram-token")
    if not tok:
        raise RuntimeError("no telegram token")
    req = urllib.request.Request("https://api.telegram.org/bot%s/%s" % (tok, method),
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError("telegram error %s: %s" % (e.code, e.read().decode()[:200].replace(tok, "***")))
    except Exception as e:
        raise RuntimeError("telegram request failed: %s" % str(e).replace(tok, "***"))


def tg_download(file_path, timeout=60):
    """Bytes of a Telegram file (file_path comes from getFile)."""
    tok = _read("telegram-token")
    if not tok:
        raise RuntimeError("no telegram token")
    try:
        with urllib.request.urlopen("https://api.telegram.org/file/bot%s/%s" % (tok, file_path), timeout=timeout) as r:
            return r.read()
    except Exception as e:
        raise RuntimeError("telegram download failed: %s" % str(e).replace(tok, "***"))


def tg_send(text):
    """Send plain text to the saved chat id. Returns the message id."""
    c = chat_id()
    if not c:
        raise RuntimeError("no chat id saved (tg-send setup)")
    r = tg_api("sendMessage", {"chat_id": c, "text": text, "disable_web_page_preview": True}, timeout=30)
    return r.get("result", {}).get("message_id")


# ---- web helpers -------------------------------------------------------------------------
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) daily-feed"}


def get_json(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.load(r)


def get_bytes(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def post_json(url, data, timeout=20):
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers=dict(UA, **{"Content-Type": "application/json"}))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def url_ok(url, timeout=15):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            return 200 <= r.status < 400
    except Exception:
        return False


def yt_exists(video_id):
    u = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote("https://www.youtube.com/watch?v=" + video_id, safe="")
    return url_ok(u)


def claude_json(prompt, model, timeout=180):
    """Headless claude call with no tools and no settings. Returns parsed JSON or None."""
    try:
        r = subprocess.run(["claude", "-p", prompt, "--model", model, "--tools", "", "--setting-sources", "",
                            "--no-session-persistence"], capture_output=True, text=True, timeout=timeout,
                           cwd=FEED_HOME if os.path.isdir(FEED_HOME) else None, stdin=subprocess.DEVNULL)
    except Exception:
        return None
    out = r.stdout.strip()
    m = re.search(r"\{.*\}", out, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None
