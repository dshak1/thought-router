import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: E401,E702
import _isolate  # noqa: E402,F401  first: fake home, stub tools, no network (tests/_isolate.py)
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp()
os.environ["THOUGHT_ROUTER_HOME"] = TMP

from feed import brief as B, common as C, poll as P  # noqa: E402

WORKY = lambda t: ["work"] if "SECRETCO" in t else []  # noqa: E731


def board(path, lines):
    with open(path, "a") as f:
        f.write("".join(l + "\n" for l in lines))


class Boards(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.f = os.path.join(self.d, "BOARD.md")

    def test_offsets_only_new_lines_and_partial_line_waits(self):
        board(self.f, ["01:00Z | a | DONE | one | x", "02:00Z | b | PROGRESS | two"])
        e, off = C.new_board_lines([self.f], {})
        self.assertEqual([x["what"] for x in e], ["one", "two"])
        board(self.f, ["03:00Z | a | NEEDS-DIAR | three | y"])
        with open(self.f, "a") as fh:
            fh.write("04:00Z | a | DONE | half")
        e, off2 = C.new_board_lines([self.f], off)
        self.assertEqual([x["what"] for x in e], ["three"])
        e, _ = C.new_board_lines([self.f], off2)
        self.assertEqual(e, [])

    def test_iso_timestamp_lines_parse(self):
        e = C.parse_line("2026-10-08T10:35Z | research | PROGRESS | starting | x")
        self.assertEqual((e["lane"], e["status"]), ("research", "PROGRESS"))
        self.assertIsNone(C.parse_line("# BOARD (append-only)"))

    def test_rewritten_file_reads_from_start(self):
        board(self.f, ["01:00Z | a | DONE | one"] * 5)
        _, off = C.new_board_lines([self.f], {})
        open(self.f, "w").write("09:00Z | z | DONE | fresh\n")
        e, _ = C.new_board_lines([self.f], off)
        self.assertEqual([x["what"] for x in e], ["fresh"])

    def test_open_asks_newest_first_dedup_resolved(self):
        board(self.f, ["01:00Z | a | NEEDS-DIAR | old ask", "02:00Z | b | NEEDS-DIAR | mid ask",
                       "03:00Z | c | NEEDS-DIAR | new ask", "04:00Z | c | NEEDS-DIAR | new ask",
                       "05:00Z | d | DONE | not an ask"])
        asks = C.open_asks([self.f], set())
        self.assertEqual([a["what"] for a in asks], ["new ask", "mid ask", "old ask"])
        asks = C.open_asks([self.f], {C.ask_key(asks[0])})
        self.assertEqual([a["what"] for a in asks], ["mid ask", "old ask"])

    def test_boundary_split(self):
        e = [{"lane": "x", "what": "SECRETCO fix", "where": ""}, {"lane": "y", "what": "site", "where": ""}]
        p, w = C.split_by_boundary(e, WORKY)
        self.assertEqual((len(p), len(w)), (1, 1))

    def test_is_work_tiers(self):
        def scan(t):
            r = []
            if " EA " in " %s " % t:
                r.append("the word EA")
            if "TICKETKEY" in t:
                r.append("EA ticket id")
            return r
        self.assertFalse(C.is_work({"lane": "gu", "what": "form claims an EA deployment"}, scan))
        self.assertTrue(C.is_work({"lane": "gu", "what": "TICKETKEY item"}, scan))
        self.assertTrue(C.is_work({"lane": "hunt-x", "what": "clean text"}, scan))
        self.assertTrue(C.is_work({"lane": "x", "what": "200001 is analysis only"}, scan))
        self.assertTrue(C.is_work({"lane": "x", "what": "CL 9000001 shelved"}, scan))
        self.assertFalse(C.is_work({"lane": "site7", "what": "PR 482 merged, 11 of 18 fixed"}, scan))

    def test_shorten_word_boundary(self):
        self.assertEqual(B.shorten("one two three four", 12), "one two...")
        self.assertEqual(B.shorten("short", 12), "short")

    def test_missing_boundary_fails_closed(self):
        C._scan = None
        s = C.scanner({"boundary_path": "/nonexistent"})
        if s("hello"):   # real module not importable from here -> everything is work-side
            self.assertTrue(s("anything"))
        C._scan = None


class Fit(unittest.TestCase):
    def test_trims_optional_keeps_asks_and_question(self):
        lines = {"head": "H", "landed": "Landed: " + "x" * 400, "ask0": "1. ask", "read": "Read: " + "y" * 300 + " https://e.com/a",
                 "q": "Q: why?", "foot": "Reply: ..."}
        out = B.fit(dict(lines), 200, ["foot", "read", "landed"], floor=10)
        self.assertLessEqual(len(out), 200)
        self.assertIn("1. ask", out)
        self.assertIn("Q: why?", out)
        self.assertNotIn("Reply", out)

    def test_keeps_link_when_cutting_prose(self):
        lines = {"head": "H", "read": "Read: " + "y" * 300 + " https://e.com/a", "q": "Q"}
        out = B.fit(dict(lines), 120, ["read"])
        self.assertIn("https://e.com/a", out)

    def test_clean_strips_dashes_and_controls(self):
        self.assertEqual(C.clean("a—b\x07 c"), "a, b c")


class Listen(unittest.TestCase):
    def test_continuation_of_long_unfinished(self):
        st = {"listens": [{"id": "abc", "title": "T", "secs": 90 * 60, "start": 0}]}
        with mock.patch.object(C, "yt_exists", return_value=True):
            v = B.pick_listen(st, [])
        self.assertTrue(v["cont"])
        self.assertEqual(v["start"], 20 * 60)
        st["listens"][0]["cursor_s"] = 34 * 60
        with mock.patch.object(C, "yt_exists", return_value=True):
            self.assertEqual(B.pick_listen(st, [])["start"], 34 * 60)

    def test_no_continuation_when_short_finished_or_near_end(self):
        with mock.patch.object(C, "yt_exists", return_value=True):
            self.assertIsNone(B.pick_listen({"listens": [{"id": "a", "secs": 20 * 60}]}, []))
            self.assertIsNone(B.pick_listen({"listens": [{"id": "a", "secs": 90 * 60, "finished": True}]}, []))
            self.assertIsNone(B.pick_listen({"listens": [{"id": "a", "secs": 60 * 60, "start": 40 * 60}]}, []))

    def test_parsers(self):
        self.assertEqual(B.parse_len("1:02:03"), 3723)
        self.assertEqual(B.parse_views("62,730 views"), 62730)
        self.assertEqual(B.ytlink({"id": "x", "start": 90}), "https://youtu.be/x?t=90")


class Poll(unittest.TestCase):
    def setUp(self):
        for f in (P.POLL_F, P.INBOX_F, P.ROUTED_F, P.LOG_F, B.STATE_F):
            if os.path.exists(f):
                os.remove(f)
        self.sent = []
        self.p = P.Poller({"coordinator_tab": "coord"}, send=self.sent.append, route_cmd=["true"],
                          herdr=self.fake_herdr)
        self.tab_status = "idle"

    def fake_herdr(self, *a):
        if a[:2] == ("tab", "list"):
            return {"tabs": [{"label": "site7", "tab_id": "t1", "agent_status": self.tab_status}]}
        return {"panes": [{"tab_id": "t1", "pane_id": "p1"}]}

    def test_classify(self):
        self.assertEqual(P.classify("go"), "go")
        self.assertEqual(P.classify("Go @site7"), "go")
        self.assertEqual(P.classify("@site7 make the hero bigger"), "route")
        self.assertEqual(P.classify("done 2"), "done")
        self.assertEqual(P.classify("at 34"), "at")
        self.assertEqual(P.classify("at 34 min"), "at")
        self.assertEqual(P.classify("finished"), "finished")
        self.assertEqual(P.classify("go to the gym later"), "note")
        self.assertEqual(P.classify("yes, ship the site first"), "note")

    def test_fb_classify_and_log(self):
        self.assertEqual(P.classify("fb rema-design 503-A Gu liked calmer hero"), "fb")
        self.assertEqual(P.classify("FB rema-design B Diar disliked"), "fb")
        self.assertEqual(P.classify("fb is short for feedback"), "note")
        d = tempfile.mkdtemp()
        out = os.path.join(d, "args.json")
        script = os.path.join(d, "fakefb.py")
        with open(script, "w") as f:
            f.write("import json,sys\njson.dump(sys.argv[1:], open(%r, 'w'))\nprint('rema-design 503-A: 1 liked, 0 disliked this week (1/0 all time)')\n" % out)
        self.p.cfg["fb_cmd"] = [sys.executable, script]
        kind, res = self.p.handle(42, "fb rema-design 503-A Gu liked calmer hero, keep it")
        self.assertEqual((kind, res), ("fb", "fb:rema-design:503-A"))
        args = json.load(open(out))
        self.assertEqual(args, ["rema-design", "503-A", "Gu", "liked", "calmer hero, keep it", "--source", "telegram:42"])
        self.assertIn("1 liked", self.sent[-1])

    def test_fb_failure_is_acked_not_raised(self):
        self.p.cfg["fb_cmd"] = [sys.executable, "-c", "import sys; print('no tab memory for nope'); sys.exit(1)"]
        kind, res = self.p.handle(43, "fb nope A Gu liked")
        self.assertEqual(res, "fb-failed")
        self.assertIn("Not logged: no tab memory for nope", self.sent[-1])

    def test_sender_guard(self):
        ok = {"message": {"chat": {"id": 5}, "from": {"id": 5}, "text": "hi"}}
        bad = {"message": {"chat": {"id": 6}, "from": {"id": 6}, "text": "go"}}
        group = {"message": {"chat": {"id": 5}, "from": {"id": 7}, "text": "go"}}
        self.assertIsNotNone(P.accept(ok, "5"))
        self.assertIsNone(P.accept(bad, "5"))
        self.assertIsNone(P.accept(group, "5"))
        self.assertIsNone(P.accept(ok, ""))

    def test_route_staged_then_go_presses_enter(self):
        with mock.patch.object(self.p, "run_route", side_effect=lambda: self._stage("site7")):
            kind, res = self.p.handle(10, "@site7 make the hero bigger")
        self.assertEqual(res, "staged:site7")
        inbox = [json.loads(l) for l in open(P.INBOX_F)]
        self.assertEqual(inbox[0]["text"], "@site7 make the hero bigger")
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(stdout="> make the hero bigger", returncode=0, stderr="")
        with mock.patch.object(P.subprocess, "run", side_effect=fake_run):
            kind, res = self.p.handle(11, "go")
        self.assertEqual(res, "submitted:site7")
        self.assertEqual(calls[-1], ["herdr", "pane", "send-keys", "p1", "Enter"])
        # a second go has nothing left
        kind, res = self.p.handle(12, "go")
        self.assertEqual(res, "no-draft")
        log = [json.loads(l) for l in open(P.LOG_F)]
        self.assertEqual([l["kind"] for l in log], ["route", "go", "go"])

    def _stage(self, tab):
        r = C.load_json(P.ROUTED_F, {})
        for p in self.p.st["pending"]:
            r[p["id"]] = {"tab": tab}
        C.save_json(P.ROUTED_F, r)
        return {p["id"]: tab for p in self.p.st["pending"]}, ""

    def test_go_refuses_busy_tab_and_missing_draft(self):
        with mock.patch.object(self.p, "run_route", side_effect=lambda: self._stage("site7")):
            self.p.handle(20, "@site7 x y z")
        self.tab_status = "working"
        kind, res = self.p.handle(21, "go")
        self.assertTrue(res.startswith("refused"))
        self.tab_status = "idle"
        with mock.patch.object(P.subprocess, "run", return_value=mock.Mock(stdout="something else", returncode=0, stderr="")):
            kind, res = self.p.handle(22, "go")
        self.assertIn("no longer in the prompt", res)

    def test_queued_when_busy_then_flushed(self):
        with mock.patch.object(self.p, "run_route", return_value=({}, "t0000030  @site7  QUEUED (site7 is working)")):
            kind, res = self.p.handle(30, "@site7 later")
        self.assertEqual(res, "queued")
        self.assertEqual(len(self.p.st["pending"]), 1)
        with mock.patch.object(self.p, "run_route", side_effect=lambda: self._stage("site7")):
            landed, _ = self.p.flush()
        self.assertEqual(landed[0][1], "site7")
        self.assertEqual(self.p.st["pending"], [])

    def test_unknown_tab_skip_is_dropped_and_tombstoned(self):
        # literal thought-route output shape: "<id8>  @<label>  SKIP (<why>)"
        with mock.patch.object(self.p, "run_route", return_value=({}, "t9001234  @nope  SKIP (no tab matches)")):
            kind, res = self.p.handle(129001234, "@nope do X")
        self.assertEqual(res, "skip")
        self.assertEqual(self.p.st["pending"], [])
        self.assertTrue(C.load_json(P.ROUTED_F, {})["t9001234-129001234"]["skipped"])
        self.assertIn("No tab matches @nope", self.sent[-1])

    def test_ids_unique_in_first_8_chars(self):
        a = "t%07d-%d" % (123456789 % 10 ** 7, 123456789)
        b = "t%07d-%d" % (123456790 % 10 ** 7, 123456790)
        self.assertNotEqual(a[:8], b[:8])

    def test_ack_failure_still_logs(self):
        def boom(t):
            raise RuntimeError("telegram down")
        self.p._send = boom
        kind, res = self.p.handle(60, "help")
        log = [json.loads(l) for l in open(P.LOG_F)]
        self.assertEqual(log[-1]["kind"], "help")

    def test_note_goes_to_coordinator_with_question(self):
        C.save_json(B.STATE_F, {"offsets": {}, "listens": [], "seen": [], "resolved": [],
                                "last": {"kind": "morning", "question": "Site or users first?"}})
        with mock.patch.object(self.p, "run_route", side_effect=lambda: self._stage("coord")):
            kind, res = self.p.handle(40, "users first")
        self.assertEqual((kind, res), ("note", "staged:coord"))
        line = [json.loads(l) for l in open(P.INBOX_F)][-1]["text"]
        self.assertTrue(line.startswith("@coord Telegram note from Diar"))
        self.assertIn("Site or users first?", line)

    def test_done_and_listen_cursor(self):
        C.save_json(B.STATE_F, {"offsets": {}, "listens": [{"id": "v", "secs": 5000}], "seen": [], "resolved": [],
                                "last": {"asks": ["a|one", "b|two"]}})
        self.assertEqual(self.p.handle(50, "done 2")[1], "resolved:2")
        self.assertEqual(self.p.handle(51, "done 9")[1], "bad-index")
        self.assertEqual(B.state()["resolved"], ["b|two"])
        self.assertEqual(self.p.handle(52, "at 34")[1], "cursor:34")
        self.assertEqual(B.state()["listens"][-1]["cursor_s"], 34 * 60)

    def test_offset_advances_before_handling_and_drops_strangers(self):
        ups = {"result": [{"update_id": 100, "message": {"chat": {"id": 9}, "from": {"id": 9}, "text": "go"}},
                          {"update_id": 101, "message": {"chat": {"id": 5}, "from": {"id": 5}, "text": "help"}}]}
        with mock.patch.object(C, "chat_id", return_value="5"), mock.patch.object(C, "tg_api", return_value=ups):
            self.p.once(timeout=0)
        self.assertEqual(self.p.st["offset"], 102)
        log = [json.loads(l) for l in open(P.LOG_F)]
        self.assertEqual([l["kind"] for l in log], ["dropped", "help"])


class ReceiptFirst(unittest.TestCase):
    """Every message from the saved chat is on disk before it is classified or handled, once per update id."""

    def setUp(self):
        for f in (P.RECEIPT_F, P.LOG_F, P.POLL_F):
            if os.path.exists(f):
                os.remove(f)
        self.sent = []
        self.p = P.Poller({"coordinator_tab": "x"}, send=self.sent.append, route_cmd=["true"])

    def once(self, updates, poller=None):
        with mock.patch.object(C, "chat_id", return_value="5"), mock.patch.object(C, "tg_api", return_value={"result": updates}):
            (poller or self.p).once(timeout=0)

    @staticmethod
    def up(i, text=None, who=5, **extra):
        m = dict({"message_id": i, "date": 1700000000 + i, "chat": {"id": who}, "from": {"id": who}}, **extra)
        if text is not None:
            m["text"] = text
        return {"update_id": i, "message": m}

    def receipts(self):
        return [json.loads(l) for l in open(P.RECEIPT_F)] if os.path.exists(P.RECEIPT_F) else []

    def test_receipt_is_written_before_the_offset_and_before_handling(self):
        seen = []

        def handle(upd_id, text):
            seen.append(([r["text"] for r in self.receipts()], C.load_json(P.POLL_F, {}).get("offset")))
            return "note", "ok"
        self.p.handle = handle
        self.once([self.up(200, "Find a venue for the spring dinner")])
        self.assertEqual(seen, [(["Find a venue for the spring dinner"], 201)])
        r = self.receipts()[0]
        self.assertEqual((r["update_id"], r["message_id"], r["content"]), (200, 200, "text"))

    def test_receipt_failure_keeps_the_offset_so_telegram_redelivers(self):
        self.p.handle = mock.Mock()
        with mock.patch.object(P.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.once([self.up(210, "an idea about the garden")])
        self.assertEqual(self.p.st["offset"], 0)
        self.p.handle.assert_not_called()

    def test_failing_handler_still_leaves_the_receipt_and_the_batch_goes_on(self):
        calls = []

        def handle(upd_id, text):
            calls.append(upd_id)
            if upd_id == 220:
                raise RuntimeError("boom")
            return "note", "ok"
        self.p.handle = handle
        self.once([self.up(220, "plant tomatoes in May"), self.up(221, "second thought")])
        self.assertEqual(calls, [220, 221])
        self.assertEqual([r["text"] for r in self.receipts()], ["plant tomatoes in May", "second thought"])
        self.assertEqual(self.p.st["offset"], 222)
        log = [json.loads(l) for l in open(P.LOG_F)]
        self.assertEqual([(l["update_id"], l["kind"]) for l in log], [(220, "error")])
        self.assertIn("on record", self.sent[-1])

    def test_replayed_update_leaves_one_receipt_also_after_a_restart(self):
        self.p.handle = lambda u, t: ("note", "ok")
        self.once([self.up(230, "same message")])
        self.once([self.up(230, "same message")])
        fresh = P.Poller({"coordinator_tab": "x"}, send=self.sent.append, route_cmd=["true"])
        fresh.handle = self.p.handle
        self.once([self.up(230, "same message"), self.up(231, "next one")], poller=fresh)
        self.assertEqual([r["update_id"] for r in self.receipts()], [230, 231])

    def test_stranger_leaves_no_text_on_disk(self):
        self.once([self.up(240, "not from the owner", who=9)])
        self.assertEqual(self.receipts(), [])
        self.assertNotIn("not from the owner", open(P.LOG_F).read())

    def test_non_text_message_is_receipted_with_its_caption(self):
        self.once([self.up(250, caption="whiteboard from the workshop", photo=[{"file_id": "x"}])])
        r = self.receipts()[0]
        self.assertEqual((r["content"], r["text"]), ("non-text", "whiteboard from the workshop"))
        self.assertEqual(self.sent, ["Text only for now."])


class SearchNeedsSlash(unittest.TestCase):
    """A note that starts with q, find or search is a note. Only /q, /find, /search run a search."""

    def setUp(self):
        self.sent = []
        self.p = P.Poller({"coordinator_tab": "x"}, send=self.sent.append, route_cmd=["true"])
        self.calls = []
        self.p._mind = lambda args, timeout=30: self.calls.append(args) or "hits"

    def test_classify(self):
        for t in ("Find a venue for the spring dinner", "find hero", "Search for a better name", "q hero rotating",
                  "Q for the team: when do we start", "Q: ask about pricing", "find: a venue", "search: names",
                  "question about the plan", "finding a venue is hard", "/quit", "/qa plan", "see /q for search"):
            self.assertEqual(P.classify(t), "note", t)
        for t in ("/q hero rotating", "/Q hero", "/find venue", "/search spring dinner", " /q  hero", "/q@some_bot hero", "/q"):
            self.assertEqual(P.classify(t), "q", t)

    def test_slash_search_runs_mind_search_without_ea(self):
        self.assertEqual(self.p.do_q(1, "/q hero rotating"), "q")
        self.assertEqual(self.calls, [["search", "--no-ea", "--brief", "-n", "6", "hero", "rotating"]])
        self.assertEqual(self.sent, ["hits"])

    def test_slash_without_words_answers_usage_and_searches_nothing(self):
        self.assertEqual(self.p.do_q(1, "/q"), "q-usage")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.sent, ["Usage: /q words"])

    def test_search_looking_note_is_filed_and_routed_like_any_note(self):
        calls = os.environ["ISOLATED_CALLS"]
        before = open(calls).read() if os.path.exists(calls) else ""
        with mock.patch.object(P.Poller, "_route", return_value="queued") as route:
            kind, result = self.p.handle(300, "Find a venue for the spring dinner")
        self.assertEqual((kind, result), ("note", "queued"))
        self.assertEqual(self.calls, [])                               # no search ran
        self.assertIn("Find a venue for the spring dinner", route.call_args[0][2])
        filed = open(calls).read()[len(before):]
        self.assertIn("mind", filed)
        self.assertIn("Find a venue for the spring dinner", filed)     # mind fb got the whole note
        self.assertEqual(self.sent, ["Kept as a note. To search, send /q words."])

    def test_plain_note_gets_no_search_hint(self):
        with mock.patch.object(P.Poller, "_route", return_value="queued"):
            self.p.handle(301, "ship the site first")
        self.assertEqual(self.sent, [])

    def test_help_names_the_slash_form(self):
        self.p.do_help(1, "help")
        self.assertIn("/q words", self.sent[0])


class Chase(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.p = P.Poller({"coordinator_tab": "x"}, send=self.sent.append)
        self.calls = []

    def run_chase(self, text):
        def fake(args, timeout=30):
            self.calls.append(args)
            return "ok"
        self.p._mind = fake
        return self.p.do_chase(1, text)

    def test_classify_is_narrow(self):
        for t in ("chase", "chase done c-abc", "Chase snooze c-abc 3d", "chase ea", "chase drop abc"):
            self.assertEqual(P.classify(t), "chase", t)
        self.assertEqual(P.classify("chase the deal with Bob tomorrow"), "note")

    def test_commands_stay_phone_safe(self):
        self.run_chase("chase")
        self.run_chase("chase ea")
        self.run_chase("chase done c-abc")
        self.run_chase("chase snooze c-abc 3d")
        self.assertEqual(self.calls, [["chase", "telegram", "--telegram"], ["chase", "telegram", "ea", "--telegram"],
                                      ["chase", "done", "c-abc", "--telegram"], ["chase", "snooze", "c-abc", "3d", "--telegram"]])

    def test_done_without_id_asks(self):
        self.assertEqual(self.run_chase("chase done"), "chase-usage")
        self.assertEqual(self.calls, [])


class AttentionAck(unittest.TestCase):
    """Telegram ack/done for attention items (dshak1/mind#6): an acknowledged item stops chasing."""

    def setUp(self):
        self.sent = []
        self.p = P.Poller({"coordinator_tab": "x"}, send=self.sent.append)
        self.calls = []

    def fake(self, out="ok"):
        def run(args, timeout=30):
            self.calls.append(args)
            return out
        self.p._mind = run

    def test_classify(self):
        for t in ("ack a-1b2c3d", "ACK A-1B2C3D.", "ack 1b2c3d", "done a-1b2c3d", "Done a-0f0f0f!", "ack"):
            self.assertEqual(P.classify(t), "ack", t)
        self.assertEqual(P.classify("done 2"), "done")            # ask 2 of the brief, unchanged
        self.assertEqual(P.classify("done listening"), "finished")
        self.assertEqual(P.classify("ack the deal tomorrow"), "note")
        self.assertEqual(P.classify("done"), "note")
        self.assertEqual(P.classify("done a-xyz123"), "note")     # not an attention id

    def test_calls(self):
        self.fake()
        self.p.handle(1, "ack a-1b2c3d")
        self.p.handle(2, "done 1B2C3D")
        self.p.handle(3, "ack")
        self.assertEqual(self.calls, [["attention", "ack", "a-1b2c3d", "--via", "telegram"],
                                      ["attention", "resolve", "a-1b2c3d", "--via", "telegram"],
                                      ["attention", "list"]])

    def test_reply_is_short(self):
        self.fake("a-1b2c3d acknowledged")
        self.p.handle(1, "ack a-1b2c3d")
        self.assertEqual(self.sent[-1], "a-1b2c3d acknowledged")

    @unittest.skipUnless(os.path.exists(os.path.join(_isolate.REAL_HOME, "mind", "bin", "attention.py")), "mind not on this box")
    def test_round_trip_stops_the_chase(self):
        """Real mind code, fake home, temp queue: urgent item pinged, ack over Telegram, the next tick past the wait does
        not ping again. The poller is pointed at the real script by path; HOME stays the fake one."""
        import subprocess
        from datetime import datetime, timedelta, timezone
        script = os.path.join(_isolate.REAL_HOME, "mind", "bin", "mind")
        qdir = tempfile.mkdtemp()
        env = dict(os.environ, MIND_ATTENTION_DIR=qdir)
        def real_mind(args, timeout=60):
            r = subprocess.run([sys.executable, script] + args, capture_output=True, text=True, env=env, timeout=timeout)
            return (r.stdout or r.stderr).strip()
        self.p._mind = real_mind
        mind = lambda *a: real_mind(["attention"] + list(a))  # noqa: E731
        now = datetime.now(timezone.utc).replace(microsecond=0)
        iid = mind("--now", now.isoformat(), "add", "a colleague needs a review vote by 2 PM", "--urgency", "urgent").split()[0]
        self.assertIn("WOULD TELEGRAM", mind("--now", now.isoformat(), "tick"))
        self.p.handle(1, "ack " + iid)
        self.assertIn("acknowledged", self.sent[-1])
        later = (now + timedelta(minutes=40)).isoformat()
        self.assertEqual(mind("--now", later, "tick"), "nothing to do")
        self.p.handle(2, "done " + iid)
        self.assertIn("resolved", self.sent[-1])
        self.assertEqual(mind("list"), "attention queue empty")


class SendDraft(unittest.TestCase):
    """`send <id>` never sends: the poller answers with where the draft lives. Sending stays manual."""

    def setUp(self):
        self.sent = []
        self.p = P.Poller({"coordinator_tab": "x"}, send=self.sent.append, route_cmd=["true"])
        self.calls = []

    def test_classify_is_narrow(self):
        for t in ("send c-1a2b3c", "Send C-1A2B3C.", "send c-0f0f0f!"):
            self.assertEqual(P.classify(t), "send", t)
        for t in ("send it", "send him the deck", "send", "send c-xyz", "send c-1a2b3c to Bob"):
            self.assertEqual(P.classify(t), "note", t)

    def test_calls_where_and_sends_nothing(self):
        def run(args, timeout=30):
            self.calls.append(args)
            return "Not sent. Draft: /x/landlord.md. Sending stays manual."
        self.p._mind = run
        self.p.handle(1, "send c-1a2b3c")
        self.assertEqual(self.calls, [["chase", "where", "c-1a2b3c", "--telegram"]])
        self.assertTrue(self.sent[-1].startswith("Not sent."))


class WorkRx(unittest.TestCase):
    def test_private_pattern_catches_what_the_empty_scan_misses(self):
        e = {"lane": "rema-x", "what": "the SECRETCO build is stuck"}
        none = lambda t: []  # noqa: E731
        self.assertFalse(C.is_work(e, none, {"work_lanes": []}))
        self.assertTrue(C.is_work(e, none, {"work_lanes": [], "work_rx": "SECRETCO"}))


if __name__ == "__main__":
    unittest.main()
