"""Telegram reply poller: Diar's replies to the bot become routed work. Outbound HTTPS only
(getUpdates long poll), same bot as tg-send, and only messages from the saved chat id count.

  @<tab> text     stage an editable draft in that herdr tab (via thought-route, idle tabs only;
                  busy tabs keep it queued and it is staged when the tab goes idle)
  go [@tab]       press Enter on the draft this poller staged last (or last in that tab)
  done N          mark ask N of the last brief as handled (it stops appearing)
  at 34           I listened to minute 34 of today's listen (tomorrow continues from there)
  finished        today's listen is finished
  a photo         saved into the screenshots folder (config screenshots_dir) as
                  "Telegram <date> <time>.png" with its caption in a .caption.txt beside it, so the
                  screenshot indexer picks it up like any other screenshot
  anything else   a note to the coordinator tab, quoting the brief's question

Every reply is logged to ~/.local/share/thought-router/telegram/replies.jsonl.
"""
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone

from . import brief as B
from . import common as C

POLL_F = os.path.join(C.TG_HOME, "poll.json")
INBOX_F = os.path.join(C.TG_HOME, "inbox.jsonl")
ROUTED_F = os.path.join(C.TG_HOME, "routed.json")
LOG_F = os.path.join(C.TG_HOME, "replies.jsonl")
GO_WINDOW_S = 6 * 3600

GO = re.compile(r"^\s*go(?:\s+@?([\w.\-]+))?\s*[.!]?\s*$", re.I)
ADDR = re.compile(r"^\s*@([\w.\-]+)\s+(.+)$", re.S)
DONE = re.compile(r"^\s*done\s+(\d)\s*$", re.I)
AT = re.compile(r"^\s*at\s+(\d{1,3})\s*(?:m|min|mins|minutes)?\s*$", re.I)
FINISHED = re.compile(r"^\s*(finished|done listening)\s*[.!]?\s*$", re.I)
HELP = re.compile(r"^\s*(help|\?|/help|/start)\s*$", re.I)


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def classify(text):
    if GO.match(text):
        return "go"
    if ADDR.match(text):
        return "route"
    if DONE.match(text):
        return "done"
    if AT.match(text):
        return "at"
    if FINISHED.match(text):
        return "finished"
    if HELP.match(text):
        return "help"
    return "note"


def accept(update, chat):
    """The sender guard: only a text message from the saved private chat counts."""
    m = update.get("message") or {}
    if not chat or str(m.get("chat", {}).get("id")) != str(chat) or str(m.get("from", {}).get("id")) != str(chat):
        return None
    return m


def photo_of(m):
    """(file_id, ext) of the photo or image document in a message, else None."""
    if m.get("photo"):
        best = max(m["photo"], key=lambda p: p.get("file_size") or p.get("width", 0) * p.get("height", 0))
        return best["file_id"], ".jpg"
    d = m.get("document") or {}
    mime = str(d.get("mime_type", ""))
    if mime.startswith("image/"):
        return d["file_id"], ".png" if mime == "image/png" else ".jpg"
    return None


class Poller:
    def __init__(self, cfg, send=None, route_cmd=None, herdr=None):
        self.cfg = cfg
        self._send = send or C.tg_send
        self.route_cmd = route_cmd or ["thought-route", "--stage", "--status", "idle"]
        self.herdr = herdr or C.herdr_json
        self.st = C.load_json(POLL_F, {"offset": 0, "staged": [], "pending": []})

    def send(self, text):
        """Ack to Diar. A Telegram failure must never skip the log line or undo an action."""
        try:
            self._send(text)
        except Exception as e:
            print("ack failed: %s" % str(e)[:200], flush=True)

    def save(self):
        C.save_json(POLL_F, self.st)

    def log(self, upd_id, kind, text, result):
        C.append_jsonl(LOG_F, {"ts": now_iso(), "update_id": upd_id, "kind": kind, "text": text[:2000], "result": result})

    # ---- staging through thought-route ------------------------------------------------
    def enqueue(self, item_id, label, text):
        C.append_jsonl(INBOX_F, {"id": item_id, "text": "@%s %s" % (label, text), "created_at": now_iso(), "source": "telegram"})
        self.st["pending"].append({"id": item_id, "tab": label, "text": text, "at": time.time()})

    def run_route(self):
        """Run thought-route against the Telegram home and return {id: tab} newly staged."""
        before = C.load_json(ROUTED_F, {})
        env = dict(os.environ, THOUGHT_ROUTER_HOME=C.TG_HOME)
        try:
            r = subprocess.run(self.route_cmd, capture_output=True, text=True, timeout=60, env=env)
            out = r.stdout + r.stderr
        except Exception as e:
            out = str(e)
        after = C.load_json(ROUTED_F, {})
        staged = {k: v.get("tab") for k, v in after.items() if k not in before and v.get("tab")}
        return staged, out

    def flush(self):
        """Stage queued items whose tab went idle; tell Diar about each one that landed."""
        if not self.st["pending"]:
            return [], ""
        staged, out = self.run_route()
        done = []
        for p in list(self.st["pending"]):
            if p["id"] in staged:
                self.st["pending"].remove(p)
                self.st["staged"].append({"id": p["id"], "tab": staged[p["id"]], "text": p["text"], "at": time.time(), "submitted": False})
                done.append((p, staged[p["id"]]))
            elif any(l.startswith(p["id"][:8]) and "  SKIP" in l for l in out.splitlines()):
                # no such tab: drop it, and tombstone it so thought-route stops re-reading it
                self.st["pending"].remove(p)
                r = C.load_json(ROUTED_F, {})
                r[p["id"]] = {"tab": None, "skipped": True, "at": now_iso()}
                C.save_json(ROUTED_F, r)
                done.append((p, None))
        self.st["staged"] = self.st["staged"][-50:]
        return done, out

    # ---- handlers -----------------------------------------------------------------------
    def handle(self, upd_id, text):
        text = C.CTRL.sub(" ", text).strip()
        kind = classify(text)
        result = getattr(self, "do_" + kind)(upd_id, text)
        self.log(upd_id, kind, text, result)
        self.save()
        return kind, result

    def _route(self, upd_id, label, body, what):
        item_id = "t%07d-%d" % (upd_id % 10 ** 7, upd_id)   # thought-route prints only 8 chars
        self.enqueue(item_id, label, " ".join(body.split()))
        landed, out = self.flush()
        for p, tab in landed:
            if p["id"] != item_id and tab:
                self.send("Queued draft now staged in %s. Reply go to submit." % tab)
        for p, tab in landed:
            if p["id"] == item_id:
                if tab:
                    self.send("%s staged in %s (not sent). Reply go to submit." % (what, tab))
                    return "staged:" + tab
                self.send("No tab matches @%s. Nothing staged." % label)
                return "skip"
        reason = "busy" if "QUEUED" in out else "not staged yet"
        self.send("%s queued for %s (%s). It goes in when the tab is idle." % (what, label, reason))
        return "queued"

    def do_route(self, upd_id, text):
        m = ADDR.match(text)
        return self._route(upd_id, m.group(1), m.group(2), "Draft")

    def do_note(self, upd_id, text):
        last = C.load_json(B.STATE_F, {}).get("last", {})
        q = last.get("question") or ""
        body = "Telegram note from Diar%s: %s" % ((' re the %s brief question "%s"' % (last.get("kind", ""), q)) if q else "", text)
        return self._route(upd_id, self.cfg["coordinator_tab"], body, "Note")

    def do_go(self, upd_id, text):
        want = (GO.match(text).group(1) or "").lower()
        cands = [s for s in self.st["staged"] if not s.get("submitted") and time.time() - s["at"] < GO_WINDOW_S
                 and (not want or want in s["tab"].lower())]
        if not cands:
            self.send("Nothing staged by me in the last 6 h%s. Not sent." % (" for @" + want if want else ""))
            return "no-draft"
        s = cands[-1]
        try:
            tabs = self.herdr("tab", "list")["tabs"]
            tab = next((t for t in tabs if t.get("label") == s["tab"]), None)
            if not tab:
                raise RuntimeError("tab %s is gone" % s["tab"])
            if tab.get("agent_status") != "idle":
                raise RuntimeError("%s is %s, not idle" % (s["tab"], tab.get("agent_status")))
            panes = [p for p in self.herdr("pane", "list")["panes"] if p["tab_id"] == tab["tab_id"]]
            if not panes:
                raise RuntimeError("tab has no pane")
            pane = panes[0]["pane_id"]
            screen = subprocess.run(["herdr", "pane", "read", pane, "--source", "recent", "--lines", "40"],
                                    capture_output=True, text=True, timeout=20).stdout
            probe = " ".join(s["text"].split())[:24]
            if probe and probe not in " ".join(screen.split()):
                raise RuntimeError("the draft is no longer in the prompt")
            r = subprocess.run(["herdr", "pane", "send-keys", pane, "Enter"], capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout).strip()[:120])
        except Exception as e:
            self.send("Not sent: %s." % e)
            return "refused:%s" % e
        s["submitted"] = True
        self.send("Sent to %s." % s["tab"])
        return "submitted:" + s["tab"]

    def do_done(self, upd_id, text):
        n = int(DONE.match(text).group(1))
        st = B.state()
        asks = st.get("last", {}).get("asks", [])
        if not 1 <= n <= len(asks):
            self.send("The last brief has %d asks. Nothing marked." % len(asks))
            return "bad-index"
        st["resolved"] = (st["resolved"] + [asks[n - 1]])[-500:]
        C.save_json(B.STATE_F, st)
        self.send("Marked ask %d done." % n)
        return "resolved:%d" % n

    def do_at(self, upd_id, text):
        m = int(AT.match(text).group(1))
        st = B.state()
        if not st["listens"]:
            self.send("No listen on record yet.")
            return "no-listen"
        st["listens"][-1]["cursor_s"] = m * 60
        C.save_json(B.STATE_F, st)
        self.send("Got it, tomorrow continues from %d min." % m)
        return "cursor:%d" % m

    def do_finished(self, upd_id, text):
        st = B.state()
        if st["listens"]:
            st["listens"][-1]["finished"] = True
            C.save_json(B.STATE_F, st)
        self.send("Marked finished. Tomorrow gets a new listen.")
        return "finished"

    def do_help(self, upd_id, text):
        self.send("@tab text: draft into a tab. go: submit my last draft. done N: ask N handled. "
                  "at 34: listen minute. finished. Anything else goes to %s as a note." % self.cfg["coordinator_tab"])
        return "help"

    def do_photo(self, upd_id, m):
        """Save a photo into the screenshots folder. The image is renamed into place last, so the
        indexer never sees a half-written file or an image without its caption."""
        folder = os.path.expanduser(self.cfg.get("screenshots_dir") or "")
        if not folder or not os.path.isdir(folder):
            self.send("Got the photo but screenshots_dir is not set. Not saved.")
            return "no-folder"
        file_id, ext = photo_of(m)
        try:
            info = C.tg_api("getFile", {"file_id": file_id})["result"]
            data = C.tg_download(info["file_path"])
        except Exception as e:
            self.send("Photo not saved: %s" % str(e)[:120])
            return "download-failed"
        when = datetime.fromtimestamp(m.get("date") or time.time())
        stem = "Telegram %s" % when.strftime("%Y-%m-%d %H%M%S")
        n, base = 1, stem
        while any(os.path.exists(os.path.join(folder, stem + e)) for e in (".png", ".jpg")):
            n += 1
            stem = "%s (%d)" % (base, n)
        part = os.path.join(folder, stem + ".part")
        with open(part, "wb") as f:
            f.write(data)
        final = os.path.join(folder, stem + ext)
        ffmpeg = shutil.which("ffmpeg")
        if ext == ".jpg" and ffmpeg and self.cfg.get("photo_to_png", True):
            final = os.path.join(folder, stem + ".png")
            r = subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "image2", "-i", part, "-frames:v", "1", final + ".tmp.png"],
                               capture_output=True, timeout=60)
            if r.returncode == 0 and os.path.exists(final + ".tmp.png"):
                os.remove(part)
                part = final + ".tmp.png"
            else:
                final = os.path.join(folder, stem + ".jpg")
        cap = " ".join((m.get("caption") or "").split())
        if cap:
            with open(os.path.join(folder, stem + ".caption.txt"), "w", encoding="utf-8") as f:
                f.write(cap)
        os.replace(part, final)
        self.send("Saved as %s. It is searchable with shot in about 2 minutes." % os.path.basename(final))
        return "saved:" + os.path.basename(final)

    # ---- loop ---------------------------------------------------------------------------
    def once(self, timeout=50):
        chat = C.chat_id()
        r = C.tg_api("getUpdates", {"offset": self.st["offset"], "timeout": timeout, "allowed_updates": ["message"]}, timeout=timeout + 20)
        for u in r.get("result", []):
            # advance first: a crash mid-handle must never replay a "go"
            self.st["offset"] = u["update_id"] + 1
            self.save()
            m = accept(u, chat)
            if m is None:
                self.log(u["update_id"], "dropped", "", "not from the saved chat")
                continue
            if photo_of(m):
                res = self.do_photo(u["update_id"], m)
                self.log(u["update_id"], "photo", m.get("caption") or "", res)
                self.save()
                continue
            if "text" not in m:
                self.send("Text and photos only for now.")
                self.log(u["update_id"], "non-text", "", "ignored")
                continue
            self.handle(u["update_id"], m["text"])
        landed, _ = self.flush()
        for p, tab in landed:
            if tab:
                self.send("Queued draft now staged in %s. Reply go to submit." % tab)
        self.save()

    def loop(self):
        backoff = 5
        while True:
            try:
                self.once()
                backoff = 5
            except Exception as e:
                msg = str(e)
                print("poll error: " + msg[:200], flush=True)
                time.sleep(60 if "409" in msg else backoff)
                backoff = min(backoff * 2, 300)
