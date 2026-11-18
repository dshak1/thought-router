"""Guest-less calls (2026-11-17): an event with no guests still gets the 30-minute heads-up when its title says it is a
call, only with `headsup_title_calls` on, and only for rows the cache writer dropped for having nobody else on them."""
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: E401,E702
import _isolate  # noqa: E402,F401  first: fake home, stub tools, no network (tests/_isolate.py)
import json  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from feed import headsup as H  # noqa: E402

FIXTURE = json.load(open(os.path.join(ROOT, "tests", "fixtures", "guestless_call.json")))["row"]
START = datetime.fromisoformat(FIXTURE["start"])
SCAN = lambda t: []  # noqa: E731  the boundary module's scan (empty), as in production


def row(key, why, title="call w sam", call=False, minutes=0):
    t = (START + timedelta(minutes=minutes)).isoformat()
    return {"key": key, "start": t, "end": t, "title": title, "who": [], "about": "", "questions": [], "call": call, "why": why}


class TitleRule(unittest.TestCase):
    def test_titles(self):
        for t in ("call w jose from rionium", "Call Mom", "w/ Sam", "w/Sam", "coffee", "Coffee chat", "Interview prep",
                  "weekly sync", "lunch with Ana", "Meet Priya", "meeting: roadmap", "CHAT WITH LEE"):
            self.assertTrue(H.title_says_call(t), t)
        for t in ("Jumah", "gym", "CMPT 300 lecture", "recall the bug", "synchronize notes", "withdraw cash", "w 3 things",
                  "chatbot demo", "dentist", "new tab w", "", None):
            self.assertFalse(H.title_says_call(t), t)

    def test_switch_reads_true_only(self):
        for v in (True, "true", "on", "1", "yes"):
            self.assertTrue(H.title_calls_on({"headsup_title_calls": v}), v)
        for v in (None, False, "", "off", "0", "dry"):
            self.assertFalse(H.title_calls_on({"headsup_title_calls": v}), v)
        self.assertFalse(H.title_calls_on({}))


class GuestlessCall(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        H.STATE_F = os.path.join(self.dir, "headsup.json")
        H.DRY_F = os.path.join(self.dir, "headsup-dry.jsonl")
        self.cache = os.path.join(self.dir, "upcoming.json")
        self.sent = []
        self.cfg = {"headsup_cache": self.cache, "work_rx": "SECRETCO", "headsup_personal": "send"}
        self.write([dict(FIXTURE)])

    def write(self, personal, ea=(), detail=()):
        json.dump({"read_at": (START - timedelta(hours=6)).isoformat(), "ea_ok": True, "personal_ok": True,
                   "ea": list(ea), "ea_detail": list(detail), "personal": personal}, open(self.cache, "w"))

    def tick(self, before, **cfg):
        return H.tick(dict(self.cfg, **cfg), now=START - timedelta(minutes=before), send=self.sent.append, scan=SCAN)

    def test_off_by_default_the_event_gets_nothing(self):
        for before in range(40, 0, -1):
            self.assertEqual(self.tick(before), [])
        self.assertEqual(self.sent, [])
        self.assertEqual(H.calls(json.load(open(self.cache))), [])

    def test_on_the_event_fires_once_with_its_title(self):
        self.assertEqual(self.tick(31, headsup_title_calls=True), [])
        out = self.tick(29, headsup_title_calls=True)
        self.assertEqual([(k, m) for k, m, _ in out], [("personal", "send")])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Call in 29 min", self.sent[0])
        self.assertIn("call w jose from rionium.", self.sent[0])
        self.assertIn("No prep on record for this one.", self.sent[0])
        self.assertEqual(self.tick(20, headsup_title_calls=True), [])
        self.assertEqual(len(self.sent), 1)

    def test_dry_mode_sends_nothing(self):
        out = self.tick(29, headsup_title_calls=True, headsup_personal="dry")
        self.assertEqual([(k, m) for k, m, _ in out], [("personal", "dry")])
        self.assertEqual(self.sent, [])

    def test_only_guestless_rows_are_promoted(self):
        whys = ["all-day", "cancelled", "marked free", "declined", "hold, travel or stay", "broadcast (28 people)",
                "recurring standup/sync", "canceled", "declined by Diar", "hold/ooo/social subject", ""]
        self.write([row("x%d" % i, w) for i, w in enumerate(whys)] + [row("solo", "no other people", title="Jumah")])
        self.assertEqual(H.calls(json.load(open(self.cache)), True), [])
        self.assertEqual(self.tick(29, headsup_title_calls=True), [])

    def test_a_real_call_is_unchanged_either_way(self):
        self.write([row("p1", "1:1", title="Jane", call=True)])
        for on in (False, True):
            self.assertEqual([c["key"] for c in H.calls(json.load(open(self.cache)), on)], ["p:p1"])

    def test_work_row_uses_the_subject_and_leaks_none_of_it(self):
        ea = [{"key": "w1", "start": FIXTURE["start"], "call": False, "why": "no other people", "people": 0, "drafts": 0},
              {"key": "w2", "start": FIXTURE["start"], "call": False, "why": "no other people", "people": 0, "drafts": 0},
              {"key": "w3", "start": FIXTURE["start"], "call": False, "why": "hold/ooo/social subject", "people": 0, "drafts": 0}]
        detail = [{"key": "w1", "subject": "SECRETCO call w Quentin", "names": []},
                  {"key": "w2", "subject": "SECRETCO build notes", "names": []},
                  {"key": "w3", "subject": "lunch with Quentin", "names": []}]
        self.write([], ea, detail)
        self.assertEqual(H.calls(json.load(open(self.cache))), [])
        self.assertEqual([c["key"] for c in H.calls(json.load(open(self.cache)), True)], ["w:w1"])
        out = self.tick(29, headsup_title_calls=True, headsup_work="send")
        self.assertEqual([(k, m) for k, m, _ in out], [("work", "send")])
        for leak in ("SECRETCO", "Quentin", "call w"):
            self.assertNotIn(leak, self.sent[0])
        self.assertIn("Work call in 29 min", self.sent[0])

    def test_work_term_in_a_personal_title_is_sent_like_work(self):
        self.write([row("p9", "no other people", title="SECRETCO call w Sam")])
        self.tick(29, headsup_title_calls=True)
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("SECRETCO", self.sent[0])
        self.assertNotIn("Sam", self.sent[0])

    def test_plan_before_and_after(self):
        day = START.astimezone().date()
        off = H.plan(self.cfg, day, scan=SCAN, title_calls=False)
        on = H.plan(self.cfg, day, scan=SCAN, title_calls=True)
        self.assertTrue(off[-1].startswith("0 heads-up"), off[-1])
        self.assertIn("1 events with no heads-up (no other people); title rule off", off[-1])
        self.assertTrue(on[-1].startswith("1 heads-up"), on[-1])
        self.assertIn("0 events with no heads-up (none); title rule on", on[-1])
        self.assertTrue(any("call w jose from rionium" in l for l in on))
        self.assertEqual(H.plan(self.cfg, day, scan=SCAN), off, "the config default is off")
        self.assertEqual(self.sent, [], "a plan sends nothing")


if __name__ == "__main__":
    unittest.main()
