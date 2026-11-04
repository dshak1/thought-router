"""No real-looking work id in a test fixture. This repo is public, so a fixture must never carry a real ticket or
changelist number. A fixture id must look fake: a run of three zeros (100001, 9000001), one repeated digit (111111), or a
straight run up or down (123456, 9876). Anything else that looks like a ticket key, a changelist or a bare ticket number
fails here, with the file and line."""
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: E401,E702
import _isolate  # noqa: E402,F401  first: fake home, stub tools, no network (tests/_isolate.py)
import os
import re
import unittest

TESTS = os.path.dirname(os.path.realpath(__file__))
SHAPES = [
    ("ticket key", re.compile(r"\b[A-Z][A-Z0-9]{1,9}-(\d{4,7})\b")),
    ("changelist", re.compile(r"\b(?:CL|changelist|change|shelf|shelved?)\s*#?\s*(\d{6,8})\b", re.I)),
    ("bare changelist", re.compile(r"(?<![\w.-])(9\d{6})(?![\w-])")),
    ("bare ticket number", re.compile(r"(?<![\w.-])(20\d{4})(?![\w-])")),
]


def looks_fake(n):
    if "000" in n or len(set(n)) == 1:
        return True
    steps = {int(b) - int(a) for a, b in zip(n, n[1:])}
    return steps in ({1}, {-1})


def real_looking(text):
    """-> [(shape, match, line number)] for ids that do not look fake."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        for shape, rx in SHAPES:
            for m in rx.finditer(line):
                if not looks_fake(m.group(1)):
                    out.append((shape, m.group(0), i))
    return out


class FixtureIds(unittest.TestCase):
    def test_detector(self):
        # built at run time, so this file never holds a real-looking id itself
        bad = ["PROJ-" + str(271828), "CL " + str(9314159), str(9271828), str(202718)]
        for b in bad:
            self.assertTrue(real_looking("x %s y" % b), b)
        for ok in ("PROJ-100001", "ABC-1234", "ABC-9876", "CL 9000001", "9000001", "200001", "123456", "c-201234", "2026-11-04",
                   "20261104", "rate 2.0", "v1.20"):
            self.assertEqual(real_looking("x %s y" % ok), [], ok)

    def test_no_real_looking_id_in_any_fixture(self):
        hits = []
        for root, _, files in os.walk(TESTS):
            if "__pycache__" in root:
                continue
            for f in files:
                p = os.path.join(root, f)
                if os.path.abspath(p) == os.path.abspath(__file__):
                    continue
                try:
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
                except OSError:
                    continue
                hits += ["%s:%d %s %s" % (os.path.relpath(p, TESTS), n, shape, m) for shape, m, n in real_looking(text)]
        self.assertEqual(hits, [], "real-looking work ids in fixtures; use a fake (100001, 9000001, 123456):\n" + "\n".join(hits))


if __name__ == "__main__":
    unittest.main()
