"""30-minute call heads-up on Telegram (dshak1/mind#4). Runs inside tg-poll's loop, which is already up all day, so it
needs no timer of its own. It reads a calendar cache that another job writes (path `headsup_cache` in the private
config) and never reads a calendar itself.

Two kinds of call:
- work calls: Telegram gets only the time and a pointer ("who, topic and questions are in the invite body on the PC").
  Names, subjects and questions never leave the PC.
- personal calls: Telegram may carry the title, who each person is (from the question bank, `mind people`), a "who is
  X?" when nothing public was found, a three-line script, the rema piece to get feedback on, and up to five questions
  on record. A message that trips the work check is sent like a work call instead.

Modes, private config: `headsup_personal` and `headsup_work`, each off | dry | send (default dry). In dry mode nothing
is sent; the text it would send is appended to headsup-dry.jsonl in the feed home.

  python3 -m feed.headsup plan [--day today|tomorrow|YYYY-MM-DD]   what would go out, and when, from the cache
"""
import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

from . import common as C

LEAD = timedelta(minutes=30)
TOO_LATE = timedelta(minutes=5)
STALE = timedelta(hours=26)
STATE_F = os.path.join(C.FEED_HOME, "headsup.json")
DRY_F = os.path.join(C.FEED_HOME, "headsup-dry.jsonl")
_last = [0.0]


def parse(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone() if t.tzinfo is None else t   # naive = this box's local time (the work calendar's times)


def hhmm(t):
    return t.astimezone().strftime("%H:%M")


def load_cache(cfg):
    path = os.path.expanduser(cfg.get("headsup_cache") or "")
    return C.load_json(path, {}) if path else {}


def calls(cache):
    """Every call in the cache as {kind, key, start, ...}. Non-calls (solo blocks, all-day, broadcasts) are dropped."""
    out = []
    for r in cache.get("ea") or []:
        if r.get("call") and parse(r.get("start")):
            out.append({"kind": "work", "key": "w:" + r["key"], "start": parse(r["start"]), "drafts": int(r.get("drafts") or 0)})
    for r in cache.get("personal") or []:
        if r.get("call") and parse(r.get("start")):
            out.append({"kind": "personal", "key": "p:" + r["key"], "start": parse(r["start"]), "title": r.get("title", ""),
                        "who": r.get("who") or [], "about": r.get("about", ""), "questions": r.get("questions") or [],
                        "link": r.get("link", ""), "people": r.get("people") or [], "unknown": r.get("unknown") or [],
                        "script": r.get("script") or [], "piece": r.get("piece")})
    return sorted(out, key=lambda c: c["start"])


def mins(c, now):
    return max(1, int(round((c["start"] - now).total_seconds() / 60)))


def work_text(c, now):
    extra = " %d drafted message%s for people on it %s waiting there too." % (
        c["drafts"], "" if c["drafts"] == 1 else "s", "is" if c["drafts"] == 1 else "are") if c.get("drafts") else ""
    return "Work call in %d min, %s. Who, topic and questions are in the Outlook invite body on the PC.%s" % (mins(c, now), hhmm(c["start"]), extra)


def personal_text(c, now):
    who = ", ".join(c["who"][:4]) + (" +%d" % (len(c["who"]) - 4) if len(c["who"]) > 4 else "")
    lines = ["Call in %d min, %s: %s%s." % (mins(c, now), hhmm(c["start"]), c["title"] or "untitled", " with " + who if who else "")]
    if c.get("about"):
        lines.append("About: " + c["about"])
    for p in c.get("people") or []:
        lines.append("Who: %s, %s%s" % (p["name"], p.get("who") or "role unknown",
                                        " (%s)" % p["expertise"][0] if p.get("expertise") else ""))
    for n in c.get("unknown") or []:
        lines.append("Who is %s? Nothing public found; reply with a line about them." % n)
    if c.get("script"):
        lines.append("Script:")
        lines += ["%d. %s" % (i + 1, l) for i, l in enumerate(c["script"][:3])]
    if c.get("piece"):
        lines.append("Feedback on: rema %s (lab %s/10) %s" % (c["piece"]["label"], c["piece"].get("score", "?"), c["piece"]["url"]))
    if c.get("questions"):
        lines.append("Ask:")
        lines += ["%d. %s" % (i + 1, q) for i, q in enumerate(c["questions"][:5])]
    else:
        lines.append("No prep on record for %s." % (who or "this one"))
    if c.get("link"):
        lines.append(c["link"])
    return "\n".join(C.clean(l) for l in lines)


def text_for(c, cfg, now, scan=None):
    if c["kind"] == "work":
        return work_text(c, now)
    t = personal_text(c, now)
    if C.is_work({"lane": "", "what": t}, scan or C.scanner(cfg), cfg):  # a work item on the personal calendar
        return work_text(dict(c, drafts=0), now).replace("Outlook invite body", "calendar entry")
    return t


def due(cs, now, fired):
    return [c for c in cs if c["key"] not in fired and c["start"] - LEAD <= now < c["start"] - TOO_LATE]


def tick(cfg, now=None, send=None, scan=None):
    """One pass. Returns [(kind, mode, text)] for each call that came due. Fires each call once."""
    now = now or datetime.now(timezone.utc)
    cache = load_cache(cfg)
    if not cache:
        return []
    read_at = parse(cache.get("read_at"))
    if not read_at or now - read_at > STALE:
        return []
    st = C.load_json(STATE_F, {"fired": {}})
    out = []
    for c in due(calls(cache), now, st["fired"]):
        mode = (cfg.get("headsup_work" if c["kind"] == "work" else "headsup_personal") or "dry").lower()
        if mode == "off":
            continue
        text = text_for(c, cfg, now, scan)
        if mode == "send":
            (send or C.tg_send)(text)
        else:
            C.append_jsonl(DRY_F, {"at": now.isoformat(timespec="seconds"), "key": c["key"], "kind": c["kind"],
                                   "start": c["start"].isoformat(), "text": text})
        st["fired"][c["key"]] = now.isoformat(timespec="seconds")
        out.append((c["kind"], mode, text))
    if out:
        cut = (now - timedelta(days=3)).isoformat()
        st["fired"] = {k: v for k, v in st["fired"].items() if v >= cut}
        C.save_json(STATE_F, st)
    return out


def maybe_tick(cfg, send=None, every=60):
    """Called from tg-poll's loop after every getUpdates round; does real work at most once a minute."""
    if time.time() - _last[0] < every:
        return []
    _last[0] = time.time()
    return tick(cfg, send=send)


def plan(cfg, day, scan=None):
    """Dry run for one day: each call, when its heads-up would go, in which mode, and the exact text."""
    cache = load_cache(cfg)
    if not cache:
        return ["no calendar cache at %s" % (cfg.get("headsup_cache") or "(headsup_cache not set)")]
    lines = ["cache read %s; work calendar %s; personal calendar %s" % (
        cache.get("read_at"), "ok" if cache.get("ea_ok") else "FAILED: %s" % cache.get("ea_error"),
        "ok" if cache.get("personal_ok") else "FAILED: %s" % cache.get("personal_error"))]
    n = 0
    for c in calls(cache):
        if c["start"].astimezone().date() != day:
            continue
        n += 1
        mode = (cfg.get("headsup_work" if c["kind"] == "work" else "headsup_personal") or "dry").lower()
        lines.append("%s at %s (%s, %s):\n  %s" % (c["kind"], hhmm(c["start"] - LEAD), "call " + hhmm(c["start"]), mode,
                                                  text_for(c, cfg, c["start"] - LEAD, scan).replace("\n", "\n  ")))
    skipped = [r for r in (cache.get("ea") or []) + (cache.get("personal") or []) if not r.get("call") and parse(r.get("start"))
               and parse(r.get("start")).astimezone().date() == day]
    lines.append("%d heads-up for %s; %d events with no heads-up (%s)" % (
        n, day.isoformat(), len(skipped), ", ".join(sorted({r.get("why", "") for r in skipped})) or "none"))
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m feed.headsup")
    ap.add_argument("cmd", choices=["plan"])
    ap.add_argument("--day", default="today")
    a = ap.parse_args(argv)
    d = date.today() if a.day == "today" else date.today() + timedelta(days=1) if a.day == "tomorrow" else date.fromisoformat(a.day)
    print("\n".join(plan(C.config(), d)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
