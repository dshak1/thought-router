"""The test suite cannot reach the real feedback log, Telegram, herdr or the network (see tests/_isolate.py)."""
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # noqa: E401,E702
import _isolate  # noqa: E402,F401  first: fake home, stub tools, no network (tests/_isolate.py)
import glob
import os
import shutil
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from feed import poll as P  # noqa: E402


class Isolation(unittest.TestCase):
    def test_home_is_fake(self):
        self.assertEqual(os.path.expanduser("~"), _isolate.HOME)
        self.assertNotEqual(os.path.realpath(_isolate.HOME), os.path.realpath(_isolate.REAL_HOME))

    def test_real_tools_are_stubs(self):
        for name in _isolate.STUBS:
            found = shutil.which(name)
            self.assertTrue(found and os.path.dirname(found) == os.path.dirname(_isolate.CALLS) + "/bin", (name, found))

    def test_writing_a_real_log_is_refused(self):
        probe = os.path.join(_isolate.REAL_HOME, "mind", "feedback", ".isolation-probe")
        try:
            with self.assertRaises(PermissionError):
                with open(probe, "a") as f:
                    f.write("x")
        finally:
            if os.path.exists(probe):  # only if the guard failed
                self.fail("the guard let a test write %s; remove it by hand" % probe)

    def test_network_is_refused(self):
        import socket
        with self.assertRaises(PermissionError):
            socket.create_connection(("192.0.2.1", 443), timeout=1)

    def test_a_note_never_reaches_the_real_feedback_log(self):
        """The bug itself: a free-text note through the poller used to run the real `mind fb`."""
        before = _isolate.fingerprint()
        sent = []
        p = P.Poller({"coordinator_tab": "x"}, send=sent.append, route_cmd=["true"])
        p.handle(1, "isolation probe note")
        self.assertEqual(_isolate.fingerprint(), before)
        with open(_isolate.CALLS) as f:
            self.assertIn("mind fb isolation probe note", f.read())

    def test_a_run_that_touches_a_real_log_fails(self):
        """Point the guard at a throwaway 'real home'; a child process appends to its feedback log; the run must exit 3."""
        import subprocess
        import tempfile
        fake_real = tempfile.mkdtemp()
        log = os.path.join(fake_real, "mind", "feedback", "pc.jsonl")
        os.makedirs(os.path.dirname(log))
        with open(log, "w") as f:
            f.write("{}\n")
        here = os.path.dirname(os.path.abspath(__file__))
        code = "import sys; sys.path.insert(0, %r); import _isolate, subprocess; subprocess.run(['sh', '-c', 'echo leak >> %s'])" % (here, log)
        env = {k: v for k, v in os.environ.items() if k not in ("ISOLATED_TEST_HOME", "ISOLATED_CALLS")}
        env.update(ISOLATE_REAL_HOME=fake_real, HOME=fake_real)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("ISOLATION BROKEN", r.stderr)

    def test_every_test_module_imports_isolate_first(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for f in sorted(glob.glob(os.path.join(here, "test_*.py"))):
            with open(f) as fh:
                code = [l for l in fh.read().splitlines() if l.strip() and not l.startswith(("#", '"""')) and not l.startswith(" ")]
            imports = [l for l in code if l.startswith(("import ", "from "))]
            first = next((l for l in imports if not l.startswith(("import os, sys", "import os", "import sys"))), "")
            self.assertTrue(first.startswith("import _isolate"), "%s: import _isolate before anything else" % os.path.basename(f))


if __name__ == "__main__":
    unittest.main()
