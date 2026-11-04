"""30-minute call heads-up (dshak1/mind#4): work calls give Telegram only a time and a pointer; personal calls may carry
detail; dry mode sends nothing; each call fires once, inside its window."""
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: E401,E702
import _isolate  # noqa: E402,F401  first: fake home, stub tools, no network (tests/_isolate.py)
import json  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from feed import common as C, headsup as H  # noqa: E402

NOW = datetime(2026, 11, 5, 17, 0, tzinfo=timezone.utc)
SCAN = lambda t: []  # noqa: E731  the boundary module's scan (empty), as in production


def iso(t):
    return t.isoformat()


class Headsup(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        H.STATE_F = os.path.join(self.dir, "headsup.json")
        H.DRY_F = os.path.join(self.dir, "headsup-dry.jsonl")
        self.cache = os.path.join(self.dir, "upcoming.json")
        self.sent = []
        self.cfg = {"headsup_cache": self.cache, "work_rx": "SECRETCO"}
        json.dump({"read_at": iso(NOW - timedelta(hours=2)), "ea_ok": True, "personal_ok": True,
                   "ea": [{"key": "w1", "start": iso(NOW + timedelta(minutes=29)), "call": True, "why": "1:1", "people": 1, "drafts": 1},
                          {"key": "w2", "start": iso(NOW + timedelta(minutes=29)), "call": False, "why": "broadcast (28 people)"}],
                   "ea_detail": [{"key": "w1", "subject": "Quentin and Diar: SECRETCO shelf", "names": ["Quentin Example"]}],
                   "personal": [{"key": "p1", "start": iso(NOW + timedelta(minutes=40)), "title": "Coffee chat with Jane", "who": ["Jane Roe"],
                                 "about": "onboarding agents at her startup", "questions": ["How do new hires learn the codebase today?"],
                                 "call": True, "why": "1:1", "link": "https://meet.example/abc",
                                "people": [{"name": "Jane Roe", "who": "Product designer at Lumen", "expertise": ["Design systems (https://l.example)"]}],
                                "unknown": ["Sam Lee"],
                                "script": ["Open: thanks for making time; Coffee chat with Jane.", "Ask: How do new hires learn the codebase today?",
                                           "Close: ask for two minutes on rema's belt piece and agree one next step."],
                                "piece": {"id": "belt", "label": "belt", "score": 9, "url": "https://lab.example/variants/lab#lab-belt"}},
                                {"key": "p2", "start": iso(NOW + timedelta(minutes=29)), "title": "Jumah", "who": [], "call": False,
                                 "why": "no other people"},
                                {"key": "p3", "start": iso(NOW + timedelta(minutes=50)), "title": "SECRETCO sync", "who": ["Sam"],
                                 "about": "", "questions": [], "call": True, "why": "1:1"}]}, open(self.cache, "w"))

    def tick(self, minutes, **cfg):
        return H.tick(dict(self.cfg, **cfg), now=NOW + timedelta(minutes=minutes), send=self.sent.append, scan=SCAN)

    def dry(self):
        if not os.path.exists(H.DRY_F):
            return []
        return [json.loads(l) for l in open(H.DRY_F)]

    def test_work_call_gives_only_time_and_pointer(self):
        out = self.tick(0)
        self.assertEqual([(k, m) for k, m, _ in out], [("work", "dry")])
        text = out[0][2]
        self.assertIn("Work call in 29 min", text)
        self.assertIn("Outlook invite body on the PC", text)
        self.assertIn("1 drafted message", text)
        for leak in ("Quentin", "SECRETCO", "shelf", "Diar"):
            self.assertNotIn(leak, text)
        self.assertEqual(self.sent, [], "dry mode sends nothing")

    def test_fires_once_inside_the_window(self):
        self.assertEqual(self.tick(-5), [])                      # 34 min ahead: not yet
        self.assertEqual(len(self.tick(0)), 1)                   # work call due
        self.assertEqual(self.tick(1), [])                       # never twice
        late = self.tick(36)                                     # coffee chat is 4 min away: too late, skipped for good
        self.assertEqual([t.split(",")[0] for _, _, t in late], ["Work call in 14 min"])   # the SECRETCO one, sent as work, honest minutes
        self.assertEqual(self.tick(37), [])
        self.assertEqual({r["key"] for r in self.dry()}, {"w:w1", "p:p3"})

    def test_personal_send_carries_detail(self):
        self.tick(0, headsup_personal="send")                    # the work call goes first, dry
        out = self.tick(11, headsup_personal="send")             # 29 min before the coffee chat
        self.assertEqual([(k, m) for k, m, _ in out], [("personal", "send")])
        self.assertEqual(len(self.sent), 1)
        for want in ("Call in 29 min", "Coffee chat with Jane", "Jane Roe", "onboarding agents", "1. How do new hires", "meet.example",
                     "Who: Jane Roe, Product designer at Lumen (Design systems", "Who is Sam Lee? Nothing public found",
                     "Script:\n1. Open:", "3. Close:", "Feedback on: rema belt (lab 9/10) https://lab.example/variants/lab#lab-belt"):
            self.assertIn(want, self.sent[0])
        self.assertEqual(self.sent[0].count("Script:"), 1)

    def test_work_stays_dry_unless_switched(self):
        self.tick(0, headsup_personal="send")
        self.assertEqual(self.sent, [])
        self.tick(11, headsup_personal="send")
        self.assertEqual(len(self.sent), 1)                      # only the personal one
        self.assertTrue(all("Work call" not in s for s in self.sent))

    def test_work_term_on_the_personal_calendar_is_sent_like_work(self):
        self.tick(0, headsup_personal="send")
        self.tick(11, headsup_personal="send")
        self.tick(21, headsup_personal="send")                   # 29 min before "SECRETCO sync"
        self.assertEqual(len(self.sent), 2)
        self.assertNotIn("SECRETCO", self.sent[1])
        self.assertNotIn("Sam", self.sent[1])
        self.assertIn("calendar entry", self.sent[1])

    def test_non_calls_never(self):
        for m in range(-10, 60, 1):
            self.tick(m)
        keys = {r["key"] for r in self.dry()}
        self.assertNotIn("w:w2", keys)
        self.assertNotIn("p:p2", keys)
        self.assertEqual(keys, {"w:w1", "p:p1", "p:p3"})

    def test_stale_cache_is_silent(self):
        c = json.load(open(self.cache))
        c["read_at"] = iso(NOW - timedelta(hours=30))
        json.dump(c, open(self.cache, "w"))
        self.assertEqual(self.tick(0), [])

    def test_poller_runs_it_and_survives_errors(self):
        from feed import poll as P
        p = P.Poller(dict(self.cfg, coordinator_tab="x", headsup_personal="send"), send=self.sent.append, route_cmd=["true"])
        H._last[0] = 0
        real = H.tick
        H.tick = lambda cfg, send=None: real(cfg, now=NOW + timedelta(minutes=11), send=send, scan=SCAN)
        try:
            out = p.headsup()
        finally:
            H.tick = real
        self.assertIn(("personal", "send"), [(k, m) for k, m, _ in out])
        self.assertEqual(len(self.sent), 1)
        H._last[0] = 0
        broken = dict(self.cfg, headsup_cache=os.path.join(self.dir, "missing", "x.json"))
        self.assertEqual(P.Poller(broken, send=self.sent.append, route_cmd=["true"]).headsup(), [])

    def test_plan_for_the_day(self):
        lines = H.plan(self.cfg, (NOW + timedelta(minutes=30)).astimezone().date(), scan=SCAN)
        self.assertIn("work calendar ok", lines[0])
        self.assertTrue(any("work at" in l for l in lines))
        self.assertTrue(lines[-1].startswith("3 heads-up"), lines[-1])
        self.assertIn("broadcast (28 people)", lines[-1])
        self.assertTrue(all("Quentin" not in l for l in lines))


if __name__ == "__main__":
    unittest.main()
