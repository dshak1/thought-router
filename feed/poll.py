"""Telegram reply poller: Diar's replies to the bot become routed work. Outbound HTTPS only
(getUpdates long poll), same bot as tg-send, and only messages from the saved chat id count.

  @<tab> text     stage an editable draft in that herdr tab (via thought-route, idle tabs only;
                  busy tabs keep it queued and it is staged when the tab goes idle)
  go [@tab]       press Enter on the draft this poller staged last (or last in that tab)
  fb <tab> <variant> <who> liked|disliked [note]
                  A/B feedback: appended to that tab's FEEDBACK.md (runs the fb_cmd from the
                  config, default `tabmem fb`), the ack carries the week's tally for the variant
  done N          mark ask N of the last brief as handled (it stops appearing)
  at 34           I listened to minute 34 of today's listen (tomorrow continues from there)
  finished        today's listen is finished
  chase [done ID | drop ID | snooze ID 3d | ea]
                  what is waiting on me (mind chase); phone-safe text only
  send ID         a drafted reply (c-xxxxxx, mind chase): nothing is sent, the answer says where the
                  draft lives (work drafts: open it on the PC). Sending stays manual.
  ack ID / done ID
                  an attention item (a-xxxxxx, mind attention): ack stops the pings, done closes it;
                  bare `ack` lists the open ones
  /q words        search the shared memory (also /find, /search). Only the slash form searches: a message that
                  starts with "q", "find" or "search" and a space or colon is a note like any other
  anything else   a note to the coordinator tab, quoting the brief's question

Receipt first: every message from the saved chat is appended to telegram/received.jsonl (raw text, fsynced, once per
update id) before the offset moves and before it is classified, so a wrong classification, a failing handler or a crash
cannot lose what was written. What was done with it is then logged to telegram/replies.jsonl.
"""
import json
import os
import re
import shutil, subprocess
import time
from datetime import datetime, timezone

from . import brief as B
from . import common as C

POLL_F = os.path.join(C.TG_HOME, "poll.json")
INBOX_F = os.path.join(C.TG_HOME, "inbox.jsonl")
ROUTED_F = os.path.join(C.TG_HOME, "routed.json")
LOG_F = os.path.join(C.TG_HOME, "replies.jsonl")
RECEIPT_F = os.path.join(C.TG_HOME, "received.jsonl")   # every inbound message, written before anything else happens
GO_WINDOW_S = 6 * 3600

GO = re.compile(r"^\s*go(?:\s+@?([\w.\-]+))?\s*[.!]?\s*$", re.I)
ADDR = re.compile(r"^\s*@([\w.\-]+)\s+(.+)$", re.S)
DONE = re.compile(r"^\s*done\s+(\d)\s*$", re.I)
AT = re.compile(r"^\s*at\s+(\d{1,3})\s*(?:m|min|mins|minutes)?\s*$", re.I)
FINISHED = re.compile(r"^\s*(finished|done listening)\s*[.!]?\s*$", re.I)
FB = re.compile(r"^\s*fb\s+@?([\w.\-]+)\s+(\S+)\s+(\S+)\s+(liked?|disliked?|likes|dislikes|\+|-)(?:\s+(.*))?$", re.I | re.S)
HELP = re.compile(r"^\s*(help|\?|/help|/start)\s*$", re.I)
# /q hero rotating: search the shared memory (mind). Slash form only. The bare words used to match ("Find a venue
# for the spring dinner" ran a search and the note was never filed), so they are notes now; `/q` alone answers with the usage.
QUERY = re.compile(r"^\s*/(?:q|find|search)(?:@\w+)?(?:\s+(.*))?$", re.I | re.S)
SEARCHISH = re.compile(r"^\s*(?:q|find|search)(?:\s*:\s*|\s+)\S", re.I)   # a note that the old grammar took for a search
STATUS = re.compile(r"^\s*(?:status|mind)\s*[.!?]?\s*$", re.I)
ACK = re.compile(r"^\s*(?:(ack)|(ack|done)\s+(?:a-)?([0-9a-f]{6}))\s*[.!]?\s*$", re.I)   # attention items (mind attention)
SEND = re.compile(r"^\s*send\s+(c-[0-9a-f]{6})\s*[.!]?\s*$", re.I)   # never sends: says where the draft is
CHASE = re.compile(r"^\s*chase(?:\s+(done|drop|snooze|ea)(?:\s+(\S+))?(?:\s+(\S+))?)?\s*[.!]?\s*$", re.I)


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def classify(text):
    if GO.match(text):
        return "go"
    if FB.match(text):
        return "fb"
    if ADDR.match(text):
        return "route"
    if DONE.match(text):
        return "done"
    if ACK.match(text):
        return "ack"
    if SEND.match(text):
        return "send"
    if AT.match(text):
        return "at"
    if FINISHED.match(text):
        return "finished"
    if HELP.match(text):
        return "help"
    if QUERY.match(text):
        return "q"
    if STATUS.match(text):
        return "status"
    if CHASE.match(text):
        return "chase"
    return "note"


def accept(update, chat):
    """The sender guard: only a text message from the saved private chat counts."""
    m = update.get("message") or {}
    if not chat or str(m.get("chat", {}).get("id")) != str(chat) or str(m.get("from", {}).get("id")) != str(chat):
        return None
    return m


class Poller:
    def __init__(self, cfg, send=None, route_cmd=None, herdr=None):
        self.cfg = cfg
        self._send = send or C.tg_send
        self.route_cmd = route_cmd or ["thought-route", "--stage", "--status", "idle"]
        self.herdr = herdr or C.herdr_json
        self.st = C.load_json(POLL_F, {"offset": 0, "staged": [], "pending": []})
        self._seen = None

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

    def receipt(self, upd_id, m):
        """Durable receipt of one accepted message, before the offset moves and before classifying. Raw text (or the
        caption of a photo, voice note or file), flushed to disk. Once per update id: a redelivery after a crash adds
        nothing. Returns True when a line was written. A failure here raises, so the offset stays and Telegram redelivers."""
        if self._seen is None:
            self._seen = set()
            try:
                with open(RECEIPT_F, encoding="utf-8") as f:
                    for line in f:
                        try:
                            self._seen.add(json.loads(line).get("update_id"))
                        except ValueError:
                            pass
            except OSError:
                pass
        if upd_id in self._seen:
            return False
        row = {"ts": now_iso(), "update_id": upd_id, "message_id": m.get("message_id"), "sent": m.get("date"),
               "content": "text" if "text" in m else "non-text", "text": m.get("text", m.get("caption", ""))}
        os.makedirs(os.path.dirname(RECEIPT_F), exist_ok=True)
        with open(RECEIPT_F, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self._seen.add(upd_id)
        return True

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
        if SEARCHISH.match(text):
            self.send("Kept as a note. To search, send /q words.")
        if shutil.which("mind") and not text.rstrip().endswith("?"):  # a note reaches every device as feedback; a question is not feedback
            try:
                subprocess.run(["mind", "fb", text, "--source", "telegram", "--no-mirror", "--no-sync"],
                               capture_output=True, text=True, timeout=20)
            except Exception:
                pass
        return self._route(upd_id, self.cfg["coordinator_tab"], body, "Note")

    def do_go(self, upd_id, text):
        want = (GO.match(text).group(1) or "").lower()
        hook = self.cfg.get("inbox_go_cmd")          # private config: `go it-xxxxxx` starts an inbox-triage code task
        if hook and re.fullmatch(r"it-[0-9a-f]{6}", want):
            r = subprocess.run(list(hook) + [want], capture_output=True, text=True, timeout=60)
            out = (r.stdout or r.stderr).strip().splitlines()
            self.send(("Started: %s" if r.returncode == 0 else "Not started: %s") % (out[-1][:160] if out else "no output"))
            return ("go-inbox:" if r.returncode == 0 else "go-inbox-refused:") + want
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

    def do_fb(self, upd_id, text):
        label, variant, who, verdict, note = FB.match(text).groups()
        cmd = list(self.cfg.get("fb_cmd") or ["tabmem", "fb"])
        cmd += [label, variant, who, verdict, " ".join((note or "").split()), "--source", "telegram:%d" % upd_id]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            out = (r.stdout.strip() or r.stderr.strip()).splitlines()
            line = out[-1] if out else ""
        except Exception as e:
            r, line = None, str(e)
        if r is None or r.returncode != 0:
            self.send("Not logged: %s" % (line[:200] or "fb command failed"))
            return "fb-failed"
        self.send("Logged. %s" % (line[:300] or "%s %s %s" % (label, variant, verdict)))
        return "fb:%s:%s" % (label, variant)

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

    def _mind(self, args, timeout=30):
        if not shutil.which("mind"):
            return "mind is not installed on this box."
        try:
            r = subprocess.run(["mind"] + args, capture_output=True, text=True, timeout=timeout)
            return (r.stdout or r.stderr or "").strip() or "(no output)"
        except Exception as e:
            return "mind failed: %s" % str(e)[:160]

    def do_q(self, upd_id, text):
        """Search the shared memory from the phone. --no-ea drops anything that looks like EA material: it never goes to Telegram."""
        words = (QUERY.match(text).group(1) or "").split()
        if not words:
            self.send("Usage: /q words")
            return "q-usage"
        out = self._mind(["search", "--no-ea", "--brief", "-n", "6"] + words)
        for i in range(0, len(out), 3800):
            self.send(out[i:i + 3800])
        return "q"

    def do_status(self, upd_id, text):
        self.send(self._mind(["status"]))
        return "status"

    def do_chase(self, upd_id, text):
        verb, ident, days = CHASE.match(text).groups()
        verb = (verb or "").lower()
        if verb in ("done", "drop", "snooze") and not ident:
            self.send("Usage: chase %s ID%s" % (verb, " 3d" if verb == "snooze" else ""))
            return "chase-usage"
        args = ["chase", verb, ident] + ([days or ""] if verb == "snooze" else []) if ident else ["chase", "telegram"] + (["ea"] if verb == "ea" else [])
        self.send(self._mind(args + ["--telegram"]))
        return "chase:%s" % (verb or "list")

    def do_send(self, upd_id, text):
        """Nothing leaves from here. The reply says where the draft is; Diar sends it himself."""
        ident = SEND.match(text).group(1).lower()
        self.send(self._mind(["chase", "where", ident, "--telegram"])[:500])
        return "send:%s" % ident

    def do_ack(self, upd_id, text):
        """Attention items: ack stops the escalation, done closes the item. The queue only holds content-minimal lines."""
        bare, verb, ident = ACK.match(text).groups()
        if bare:
            self.send(self._mind(["attention", "list"])[:3800])
            return "ack-list"
        verb = verb.lower()
        out = self._mind(["attention", "ack" if verb == "ack" else "resolve", "a-" + ident.lower(), "--via", "telegram"])
        self.send(out[:500])
        return "attention:%s" % verb

    def do_help(self, upd_id, text):
        self.send("@tab text: draft into a tab. go: submit my last draft. fb tab variant who liked|disliked note: A/B feedback. "
                  "done N: ask N handled. ack ID / done ID: an attention item. send ID: where that draft is (nothing is sent). /q words: search the shared memory. status: devices. chase: what is waiting on you. "
                  "at 34: listen minute. finished. Anything else goes to %s as a note." % self.cfg["coordinator_tab"])
        return "help"

    # ---- loop ---------------------------------------------------------------------------
    def once(self, timeout=50):
        chat = C.chat_id()
        r = C.tg_api("getUpdates", {"offset": self.st["offset"], "timeout": timeout, "allowed_updates": ["message"]}, timeout=timeout + 20)
        for u in r.get("result", []):
            m = accept(u, chat)
            if m is not None:
                self.receipt(u["update_id"], m)     # receipt first: nothing below can lose the message
            # advance before handling: a crash mid-handle must never replay a "go"
            self.st["offset"] = u["update_id"] + 1
            self.save()
            if m is None:
                self.log(u["update_id"], "dropped", "", "not from the saved chat")
                continue
            if "text" not in m:
                self.send("Text only for now.")
                self.log(u["update_id"], "non-text", "", "ignored")
                continue
            try:
                self.handle(u["update_id"], m["text"])
            except Exception as e:  # the receipt holds the text; say so, log it, go on with the rest of the batch
                print("handle error: " + str(e)[:200], flush=True)
                self.log(u["update_id"], "error", m["text"], "handler failed: %s" % str(e)[:200])
                self.send("Kept your message, but handling it failed. It is on record.")
                self.save()
        landed, _ = self.flush()
        for p, tab in landed:
            if tab:
                self.send("Queued draft now staged in %s. Reply go to submit." % tab)
        self.save()

    def headsup(self):
        """30-minute call heads-up (feed/headsup.py), checked after every getUpdates round, real work once a minute."""
        try:
            from . import headsup as HU
            out = HU.maybe_tick(self.cfg, send=self.send)
            for kind, mode, _ in out:
                print("headsup %s %s" % (kind, mode), flush=True)
            return out
        except Exception as e:  # never stops the poller
            print("headsup error: " + str(e)[:200], flush=True)
            return []

    def loop(self):
        backoff = 5
        while True:
            try:
                self.once()
                self.headsup()
                backoff = 5
            except Exception as e:
                msg = str(e)
                print("poll error: " + msg[:200], flush=True)
                time.sleep(60 if "409" in msg else backoff)
                backoff = min(backoff * 2, 300)
