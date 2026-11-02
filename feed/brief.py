"""Morning brief (07:00) and evening check-in (21:00), sent to Diar's own Telegram chat.

The script gathers facts deterministically (boards, sources, links), a headless claude call only
composes the wording, and the script then checks every link and the character budget. Anything
the work boundary flags is reduced to a count before it can reach the model or Telegram.
"""
import datetime as dt
import html
import os
import re
import time
import urllib.parse

from . import common as C

STATE_F = os.path.join(C.FEED_HOME, "state.json")
SHOWER_MIN = 20          # assumed minutes listened per morning, for continuations
LONG_S = 35 * 60         # a listen longer than this continues the next day


def state():
    return C.load_json(STATE_F, {"offsets": {}, "listens": [], "seen": [], "resolved": [], "last": {}})


def recent_files(files, hours):
    now = time.time()
    return [f for f in files if now - os.path.getmtime(f) < hours * 3600]


# ---- facts ---------------------------------------------------------------------------------
def thesis_text(cfg):
    best = None
    for g in cfg.get("thesis_globs") or []:   # first glob with a match wins, newest file within it
        hits = C.glob.glob(os.path.expanduser(g))
        if hits:
            best = max(hits, key=os.path.getmtime)
            break
    if not best:
        return ""
    try:
        txt = open(best, encoding="utf-8").read()
    except OSError:
        return ""
    txt = re.sub(r"^---.*?---", "", txt, flags=re.S)
    return " ".join(txt.split())[:1500]


def today_topics(cfg, scan):
    """First heading line of each lane prompt in the newest lane dir, personal ones only."""
    g = cfg.get("lane_prompts_glob")
    if not g:
        return []
    files = C.glob.glob(os.path.expanduser(g))
    if not files:
        return []
    newest_dir = max({os.path.dirname(f) for f in files}, key=os.path.getmtime)
    out = []
    for f in sorted(files):
        if os.path.dirname(f) != newest_dir:
            continue
        try:
            first = open(f, encoding="utf-8").read(600)
        except OSError:
            continue
        head = C.clean(first.splitlines()[0].lstrip("# ")) if first else ""
        lane = os.path.basename(f)[len("PROMPT-"):-3] if os.path.basename(f).startswith("PROMPT-") else ""
        if head and not C.is_work({"lane": lane, "what": head}, scan, cfg):
            out.append(head[:160])
    return out


def youtube_search(query, limit=8):
    try:
        d = C.post_json("https://www.youtube.com/youtubei/v1/search",
                        {"context": {"client": {"clientName": "WEB", "clientVersion": "2.20250101.00.00", "hl": "en"}},
                         "query": query})
    except Exception:
        return []
    vids = []

    def walk(o):
        if isinstance(o, dict):
            if "videoRenderer" in o:
                vids.append(o["videoRenderer"])
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(d)
    out = []
    for v in vids[:limit]:
        secs = parse_len(v.get("lengthText", {}).get("simpleText", ""))
        if not secs:
            continue
        out.append({"id": v["videoId"], "title": C.clean(v["title"]["runs"][0]["text"]), "secs": secs,
                    "views": parse_views(v.get("viewCountText", {}).get("simpleText", "")),
                    "age": v.get("publishedTimeText", {}).get("simpleText", ""),
                    "channel": C.clean((v.get("ownerText", {}).get("runs") or [{}])[0].get("text", "")),
                    "query": query})
    return out


def parse_len(s):
    parts = [p for p in s.split(":") if p.isdigit()]
    if not parts:
        return 0
    n = 0
    for p in parts:
        n = n * 60 + int(p)
    return n


def parse_views(s):
    d = re.sub(r"[^\d]", "", s or "")
    return int(d) if d else 0


def listen_candidates(queries, seen):
    out, ids = [], set(seen)
    for q in queries:
        for v in youtube_search(q):
            if v["id"] in ids or not (12 * 60 <= v["secs"] <= 150 * 60) or v["views"] < 2000:
                continue
            if re.search(r"\b(years?)\b", v["age"]) and not re.search(r"\b1 year\b", v["age"]):
                continue  # older than ~2 years
            ids.add(v["id"])
            out.append(v)
    return out


def hn_candidates(keywords, seen, days=4):
    out, urls = [], set(seen)
    since = int(time.time()) - days * 86400
    for k in keywords:
        try:
            d = C.get_json("https://hn.algolia.com/api/v1/search?tags=story&numericFilters=created_at_i>%d,points>20&query=%s"
                           % (since, urllib.parse.quote(k)))
        except Exception:
            continue
        for h in d.get("hits", [])[:6]:
            u = h.get("url") or "https://news.ycombinator.com/item?id=%s" % h.get("objectID")
            if u in urls:
                continue
            urls.add(u)
            out.append({"title": C.clean(h.get("title")), "url": u, "points": h.get("points", 0),
                        "src": "HN", "hn": "https://news.ycombinator.com/item?id=%s" % h.get("objectID")})
    return out


def yc_blog_candidates(seen, n=6):
    try:
        b = C.get_bytes("https://www.ycombinator.com/blog/rss/").decode("utf-8", "replace")
    except Exception:
        return []
    out = []
    for item in re.findall(r"<item>(.*?)</item>", b, re.S)[:n]:
        t = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", item, re.S)
        l = re.search(r"<link>(.*?)</link>", item, re.S)
        if t and l and l.group(1).strip() not in seen:
            out.append({"title": C.clean(html.unescape(t.group(1))), "url": l.group(1).strip(), "src": "YC blog"})
    return out


def research_pick(cfg, seen):
    """Today's best item from the research sweep (cfg research_json), if it ran today and is new."""
    p = os.path.expanduser(cfg.get("research_json") or "")
    d = C.load_json(p, {}) if p else {}
    if d.get("date") != dt.date.today().isoformat() or not d.get("url") or d["url"] in seen:
        return None
    return {"title": C.clean(d.get("title")), "url": d["url"], "src": "research", "why": C.clean(d.get("why"))}


def pick_listen(st, cands):
    """Continuation of yesterday's long listen if unfinished, else the model's or the top pick."""
    if st["listens"]:
        last = st["listens"][-1]
        if not last.get("finished") and last.get("secs", 0) > LONG_S:
            start = last.get("cursor_s", last.get("start", 0) + SHOWER_MIN * 60)
            if start < last["secs"] - 5 * 60 and C.yt_exists(last["id"]):
                return dict(last, start=start, cont=True)
    return None


def ytlink(v):
    t = int(v.get("start") or 0)
    return "https://youtu.be/%s%s" % (v["id"], "?t=%d" % t if t else "")


def mins(secs):
    return "%d min" % round(secs / 60)


# ---- compose -------------------------------------------------------------------------------
def mind_line(hours=24):
    """One line on what the other devices and agents fed into the shared memory (dshak1/mind) since yesterday."""
    import os, subprocess, json as _json
    repo = os.path.expanduser("~/mind")
    if not os.path.isdir(os.path.join(repo, ".git")):
        return ""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fb = {}
    fdir = os.path.join(repo, "feedback")
    for name in (os.listdir(fdir) if os.path.isdir(fdir) else []):
        if not name.endswith(".jsonl"):
            continue
        for line in open(os.path.join(fdir, name), encoding="utf-8"):
            try:
                e = _json.loads(line)
            except Exception:
                continue
            if e.get("ts", "") >= since and e.get("source") not in ("test", "install"):
                fb[e.get("device", "?")] = fb.get(e.get("device", "?"), 0) + 1
    mem = {}
    try:
        out = subprocess.run(["git", "-C", repo, "log", "--since=%dh" % hours, "--format=%x00%s", "--name-only", "--", "memory"],
                             capture_output=True, text=True, timeout=20).stdout
        dev = ""
        for line in out.split("\n"):
            if line.startswith("\x00"):
                dev = line[1:].split(" ")[0]
            elif line.strip() and dev:
                mem.setdefault(dev, set()).add(line.strip())
    except Exception:
        pass
    parts = []
    if fb:
        parts.append("%d feedback (%s)" % (sum(fb.values()), ", ".join("%s %d" % (d, n) for d, n in sorted(fb.items()))))
    if mem:
        parts.append("memory changes from " + ", ".join("%s (%d files)" % (d, len(f)) for d, f in sorted(mem.items())))
    return ("Synced: " + "; ".join(parts) + ".") if parts else ""


def chase_text(mode):
    """What `mind chase` says is waiting on Diar. The tool writes phone-safe text; the callers re-check it."""
    import shutil, subprocess
    if not shutil.which("mind"):
        return ""
    try:
        r = subprocess.run(["mind", "chase", mode], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def summarize_work(work):
    if not work:
        return ""
    n_done = sum(1 for e in work if e["status"] == "DONE")
    return "work-side: %d done (BOARD on the PC)" % n_done if n_done else "work-side: %d updates" % len(work)


def shorten(text, n):
    """Cut at a word boundary to at most n chars, marking the cut with '...'."""
    text = text.strip()
    if len(text) <= n:
        return text
    cut = text[:max(n - 3, 0)].rsplit(" ", 1)[0].rstrip(" ,.;:")
    return cut + "..."


def fit(lines, max_chars, order, floor=34, drop_first=("foot",)):
    """Make the message fit. First shorten the prose of the named optional lines (in order) down
    to a floor, keeping their links; then drop them whole in the same order. Lines not named
    (header, asks, question) are never touched."""
    def total():
        return len("\n".join(l for l in lines.values() if l))
    for key in drop_first:
        if total() > max_chars:
            lines[key] = ""
    for key in order:
        over = total() - max_chars
        if over <= 0:
            break
        line = lines.get(key) or ""
        url = re.search(r"https?://\S+", line)
        prose = line.replace(url.group(0), "").rstrip() if url else line
        target = max(len(prose) - over, floor)
        if target < len(prose):
            lines[key] = (shorten(prose, target) + (" " + url.group(0) if url else "")).strip()
    for key in order:
        if total() <= max_chars:
            break
        lines[key] = ""
    return "\n".join(l for l in lines.values() if l)[:max_chars]


def morning(cfg, test=False, send=True):
    st = state()
    scan = C.scanner(cfg)
    files = C.board_files(cfg)
    new, offsets = C.new_board_lines(files, st["offsets"])
    landed = [e for e in new if e["status"] == "DONE"]
    pers_landed, work_landed = C.split_by_boundary(landed, scan, cfg)
    all_asks = C.open_asks(recent_files(files, 72), set(st["resolved"]), limit=40)
    p_asks, w_asks = C.split_by_boundary(all_asks, scan, cfg)
    pers_asks = [(a, True) for a in p_asks[:3]]
    topics = today_topics(cfg, scan)
    thesis = thesis_text(cfg)
    # keep only the sentences of the thesis that carry no work content
    thesis = " ".join(x for x in re.split(r"(?<=[.!?])\s+", thesis) if not C.is_work({"what": x}, scan, cfg))

    # 1) search queries for today's listen and idea
    q = C.claude_json(
        "You pick search queries for a founder's morning listen. Today's work lanes:\n- " + "\n- ".join(topics[:12]) +
        "\nProduct thesis: " + (thesis[:600] or "n/a") +
        '\nReturn JSON only: {"youtube":[3 YouTube search queries for a talk or podcast episode that helps with TODAY\'s work, '
        'concrete, 3-7 words each],"keywords":[3 short Hacker News search terms on the thesis]}', cfg["model"], timeout=120) or {}
    queries = [C.clean(x) for x in (q.get("youtube") or []) if C.clean(x)][:3] or cfg["fallback_queries"]
    keywords = [C.clean(x) for x in (q.get("keywords") or []) if C.clean(x)][:3] or cfg["thesis_keywords"]

    cont = pick_listen(st, [])
    cands = [] if cont else listen_candidates(queries, [l["id"] for l in st["listens"]])
    reads = hn_candidates(keywords, st["seen"]) + yc_blog_candidates(st["seen"])

    facts = {
        "landed_personal": ["%s: %s" % (e["lane"], e["what"][:220]) for e in pers_landed][-12:],
        "landed_work_count": len(work_landed),
        "asks": ["%s: %s" % (a["lane"], a["what"][:220]) for a, _ in pers_asks],
        "listen_candidates": [{"i": i, "title": v["title"], "channel": v["channel"], "len": mins(v["secs"]), "views": v["views"], "age": v["age"]} for i, v in enumerate(cands[:15])],
        "read_candidates": [{"i": i, "title": r["title"], "src": r["src"], "points": r.get("points")} for i, r in enumerate(reads[:20])],
        "topics": topics[:12],
        "thesis": thesis[:600],
    }
    comp = C.claude_json(
        "Write the parts of a founder's 07:00 Telegram brief. Voice: plain, short, direct, first names, no em dashes, "
        "no hype words (excited, leverage, seamless, unlock), no exclamation marks. Facts as JSON:\n" + C.json.dumps(facts) +
        '\nReturn JSON only: {"landed": "<=120 chars, what landed overnight from landed_personal, or empty",'
        ' "asks": ["one line <=72 chars per item in asks, same order: the action Diar must take"],'
        ' "listen_i": index into listen_candidates (most useful for today\'s work), "listen_why": "<=50 chars",'
        ' "read_i": index into read_candidates for today\'s work, "read_why": "<=75 chars: what it is and why it matters today",'
        ' "idea_i": a different index into read_candidates with a concrete product or technical idea relevant to the thesis (never news about people or hires), "idea": "<=80 chars: the idea and how it applies to us",'
        ' "question": "<=100 chars, one specific question for Diar whose answer changes what the agents do today"}',
        cfg["model"], timeout=180) or {}

    # 2) assemble with verified links and deterministic fallbacks
    listen = cont
    if not listen and cands:
        order = []
        li = comp.get("listen_i")
        if isinstance(li, int) and 0 <= li < len(cands):
            order.append(cands[li])
        order += sorted(cands, key=lambda v: -v["views"])
        for v in order:
            if C.yt_exists(v["id"]):
                listen = dict(v, start=0)
                break
    read = idea = None
    read_own = idea_own = False   # True when the model's text describes this exact item
    ri, ii = comp.get("read_i"), comp.get("idea_i")
    pool = [r for r in reads]
    if isinstance(ri, int) and 0 <= ri < len(reads) and C.url_ok(reads[ri]["url"]):
        read, read_own = reads[ri], True
    rp = research_pick(cfg, st["seen"])   # the research sweep's top item owns the idea slot
    if rp and C.url_ok(rp["url"]):
        idea = rp
    elif isinstance(ii, int) and 0 <= ii < len(reads) and reads[ii] is not read and C.url_ok(reads[ii]["url"]):
        idea, idea_own = reads[ii], True
    for r in sorted(pool, key=lambda r: -(r.get("points") or 0)):
        if read and idea:
            break
        if r is read or r is idea or not C.url_ok(r["url"]):
            continue
        if not read:
            read = r
        elif not idea:
            idea = r

    day = dt.datetime.now().strftime("%a %b %-d")
    lines = {"head": ("TEST. " if test else "") + "Morning brief, " + day}
    landed_txt = C.clean(comp.get("landed")) if pers_landed else ""
    if C.is_work({"what": landed_txt}, scan, cfg):
        landed_txt = ""
    if not landed_txt and pers_landed:
        landed_txt = "; ".join("%s: %s" % (e["lane"], e["what"][:50]) for e in pers_landed[-3:])
    wl = summarize_work(work_landed)
    landed_txt = landed_txt.rstrip(".")
    lines["landed"] = "Landed: " + "; ".join(x for x in (landed_txt, wl) if x) if (landed_txt or wl) else "Landed: nothing new on the boards overnight."
    try:
        ml = mind_line()
        if ml:
            lines["sync"] = ml   # what the Mac, the phone and the other agents fed into the shared memory
    except Exception:
        pass
    ask_lines = comp.get("asks") if isinstance(comp.get("asks"), list) and len(comp.get("asks")) == len(pers_asks) else None
    for i, (a, ok) in enumerate(pers_asks):
        txt = C.clean(ask_lines[i]) if ask_lines else ""
        if not ok or not txt or "work-side" in txt.lower() or C.is_work({"what": txt}, scan, cfg):
            txt = "%s: %s" % (a["lane"], a["what"][:80]) if ok else "work-side ask, see BOARD on the PC"
        lines["ask%d" % i] = "%d. %s" % (i + 1, shorten(txt, 80))
    if w_asks:
        lines["askw"] = "+%d work-side (BOARD on the PC)" % len(w_asks)
    if not pers_asks and not w_asks:
        lines["ask0"] = "Needs you: nothing open on the boards."
    ch = chase_text("brief")
    if ch:
        lines["chase"] = ch
    if read:
        lines["read"] = "Read: %s %s" % (shorten((read_own and C.clean(comp.get("read_why"))) or read["title"], 80), read["url"])
    if listen:
        tag = "Continue" if listen.get("cont") else "Listen"
        frm = " from %s" % mins(listen["start"]) if listen.get("start") else ""
        why = "" if listen.get("cont") else C.clean(comp.get("listen_why"))
        lines["listen"] = "%s: %s (%s%s). %s %s" % (tag, shorten(listen["title"], 60), mins(listen["secs"]), frm, shorten(why, 50), ytlink(listen))
    if idea:
        txt = idea.get("why") or (idea_own and C.clean(comp.get("idea"))) or idea["title"]
        lines["idea"] = "Idea: %s %s" % (shorten(txt, 85), idea["url"])
    question = C.clean(comp.get("question")) or "What is the one thing that must be true by tonight?"
    if C.is_work({"what": question}, scan, cfg):
        question = "What is the one thing that must be true by tonight?"
    lines["q"] = "Q: " + question
    lines["foot"] = "Reply: answer | @tab text | go | done N | at 34"
    for k in list(lines):
        if lines[k] and C.is_work({"what": lines[k]}, scan, cfg):
            lines[k] = ""   # belt and braces: no work content in clear
    text = fit(lines, cfg["max_chars"], ["landed", "listen", "read", "idea"])
    text = text.translate(C.DASHES)

    mid = C.tg_send(text) if send else None
    if not test:
        st["offsets"] = offsets
        if listen:
            rec = {k: listen[k] for k in ("id", "title", "secs", "start") if k in listen}
            rec["date"] = dt.date.today().isoformat()
            if listen.get("cont"):
                st["listens"][-1].update(start=listen["start"], date=rec["date"])
                st["listens"][-1].pop("cursor_s", None)
            else:
                st["listens"].append(rec)
        st["seen"] = (st["seen"] + [r["url"] for r in (read, idea) if r])[-300:]
        st["listens"] = st["listens"][-60:]
        st["last"] = {"kind": "morning", "message_id": mid, "question": question, "sent": time.time(),
                      "asks": [C.ask_key(a) for a, _ in pers_asks]}
        C.save_json(STATE_F, st)
    return text


def overnight_plan(scan, cfg=None):
    out = []
    try:
        tabs = C.herdr_json("tab", "list")["tabs"]
        working = [t["label"] for t in tabs if t.get("agent_status") == "working"]
        pers = [w for w in working if not C.is_work({"lane": w}, scan, cfg)]
        n_work = len(working) - len(pers)
        if working:
            out.append("%d tabs working%s%s" % (len(working), ": " + ", ".join(pers[:6]) if pers else "",
                                                 " (+%d work-side)" % n_work if n_work else ""))
    except Exception:
        pass
    try:
        r = C.subprocess.run(["systemctl", "--user", "list-timers", "--no-legend", "--no-pager"], capture_output=True, text=True, timeout=15)
        units = re.findall(r"(\S+)\.timer", r.stdout)
        mine = [u for u in units if not u.startswith(("ubuntu", "launchpadlib"))]
        if mine:
            out.append("timers: " + ", ".join(mine[:5]))
    except Exception:
        pass
    return "; ".join(out)


def evening(cfg, test=False, send=True):
    st = state()
    scan = C.scanner(cfg)
    files = C.board_files(cfg)
    new, offsets = C.new_board_lines(files, st["offsets"])
    done = [e for e in new if e["status"] == "DONE"]
    pers, work = C.split_by_boundary(done, scan, cfg)
    needs = [e for e in new if e["status"] in ("NEEDS-DIAR", "NEEDS")]
    plan = overnight_plan(scan, cfg)
    comp = {}
    if pers:
        comp = C.claude_json(
        "Write two parts of a founder's 21:00 Telegram check-in. Voice: plain, short, direct, no em dashes, no hype words. "
        "Personal lanes that shipped today:\n- " + "\n- ".join("%s: %s" % (e["lane"], e["what"][:220]) for e in pers[-15:]) +
        '\nReturn JSON only: {"shipped": "<=260 chars summary of what shipped, concrete, with numbers", '
        '"question": "<=110 chars, one feedback question about today\'s output that would change tomorrow"}',
        cfg["model"], timeout=150) or {}
    day = dt.datetime.now().strftime("%a %b %-d")
    lines = {"head": ("TEST. " if test else "") + "Evening check-in, " + day}
    shipped = C.clean(comp.get("shipped")) if pers else ""
    if pers and (not shipped or C.is_work({"what": shipped}, scan, cfg)):
        shipped = "; ".join("%s: %s" % (e["lane"], e["what"][:60]) for e in pers[-4:])
    shipped = shipped.rstrip(".")
    wl = summarize_work(work)
    lines["shipped"] = "Shipped: " + ("; ".join(x for x in (shipped, wl) if x) or "nothing marked DONE on the boards since the morning.")
    if needs:
        lines["needs"] = "New asks for you: %d (in tomorrow's brief)" % len(needs)
    q = C.clean(comp.get("question")) or "What should the agents stop doing tomorrow?"
    if C.is_work({"what": q}, scan, cfg):
        q = "What should the agents stop doing tomorrow?"
    due = chase_text("due")
    if due:
        lines["chase"] = due
    lines["q"] = "Q: " + q
    lines["night"] = "Overnight: " + (plan or "nothing scheduled") + "; brief at 07:00"
    lines["foot"] = "Reply: answer, @tab text, go"
    text = fit(lines, cfg["max_chars"], ["shipped", "night"]).translate(C.DASHES)
    mid = C.tg_send(text) if send else None
    if not test:
        st["offsets"] = offsets
        st["last"] = {"kind": "evening", "message_id": mid, "question": q, "sent": time.time(), "asks": st.get("last", {}).get("asks", [])}
        C.save_json(STATE_F, st)
    return text


def init(cfg):
    """Start counting board lines from now, so the first real brief does not replay history."""
    st = state()
    files = C.board_files(cfg)
    _, ends = C.new_board_lines(files, {})
    fresh = set(recent_files(files, 18))   # boards touched in the last 18 h count as overnight
    st["offsets"] = {f: (0 if f in fresh else ends[f]) for f in ends}
    C.save_json(STATE_F, st)
    return len(st["offsets"])
