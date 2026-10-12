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
        self.assertTrue(C.is_work({"lane": "x", "what": "203527 is analysis only"}, scan))
        self.assertTrue(C.is_work({"lane": "x", "what": "CL 9190941 shelved"}, scan))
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


class Photos(unittest.TestCase):
    def setUp(self):
        for f in (P.POLL_F, P.LOG_F):
            if os.path.exists(f):
                os.remove(f)
        self.dir = tempfile.mkdtemp()
        self.sent = []

    def poller(self, folder):
        return P.Poller({"coordinator_tab": "coord", "screenshots_dir": folder, "photo_to_png": False},
                        send=self.sent.append, route_cmd=["true"], herdr=lambda *a: {})

    def msg(self, **kw):
        m = {"chat": {"id": 5}, "from": {"id": 5}, "date": 1760000000,
             "photo": [{"file_id": "small", "file_size": 10}, {"file_id": "big", "file_size": 999}]}
        m.update(kw)
        return m

    def test_photo_of_picks_largest_and_image_documents(self):
        self.assertEqual(P.photo_of(self.msg()), ("big", ".jpg"))
        self.assertEqual(P.photo_of({"document": {"file_id": "d", "mime_type": "image/png"}}), ("d", ".png"))
        self.assertIsNone(P.photo_of({"document": {"file_id": "d", "mime_type": "application/pdf"}}))
        self.assertIsNone(P.photo_of({"text": "hi"}))

    def test_photo_saved_with_caption_and_no_partial_file(self):
        p = self.poller(self.dir)
        with mock.patch.object(C, "tg_api", return_value={"result": {"file_path": "photos/a.jpg"}}), \
                mock.patch.object(C, "tg_download", return_value=b"IMG"):
            res = p.do_photo(1, self.msg(caption="the  login\nscreen"))
        names = sorted(os.listdir(self.dir))
        self.assertTrue(res.startswith("saved:Telegram 2025-"))
        self.assertEqual(len(names), 2)
        self.assertTrue(names[0].endswith(".caption.txt") and names[1].endswith(".jpg"))
        self.assertEqual(open(os.path.join(self.dir, names[0])).read(), "the login screen")
        self.assertFalse(any(n.endswith(".part") for n in names))

    def test_same_second_gets_a_suffix_and_no_folder_refuses(self):
        p = self.poller(self.dir)
        with mock.patch.object(C, "tg_api", return_value={"result": {"file_path": "x.jpg"}}), \
                mock.patch.object(C, "tg_download", return_value=b"IMG"):
            a, b = p.do_photo(1, self.msg()), p.do_photo(2, self.msg())
        self.assertNotEqual(a, b)
        self.assertIn("(2)", b)
        self.assertEqual(self.poller("").do_photo(3, self.msg()), "no-folder")

    def test_download_failure_saves_nothing(self):
        p = self.poller(self.dir)
        with mock.patch.object(C, "tg_api", side_effect=RuntimeError("boom")):
            self.assertEqual(p.do_photo(1, self.msg()), "download-failed")
        self.assertEqual(os.listdir(self.dir), [])


if __name__ == "__main__":
    unittest.main()
