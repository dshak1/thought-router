"""Import this FIRST in every test module. Tests run against a fake home, so nothing a test does can reach the real
feedback log, chase store, inbox, attention queue, Telegram, herdr or the network.

Why: an unisolated poller test handled the note "users first", the poller ran the real `mind fb`, and the line was
filed into the real shared feedback log as a Telegram note from the owner, ten times. An agent then acted on it.

What it does, once per process:
- HOME points at a temp dir; every PATH entry under the real home is dropped.
- `mind`, `tg-send`, `herdr`, `thought-route`, `tabmem`, `claude`, `handoff` resolve to stubs that only append their
  arguments to $ISOLATED_CALLS and exit 0.
- An audit hook refuses, in this process, any write, rename or delete under the protected real paths, and any socket
  connection that is not local.
- At exit, if a protected real file changed during the run, the run fails (exit status 3) and names the file.
"""
import atexit
import hashlib
import os
import sys
import tempfile

REAL_HOME = os.environ.get("ISOLATE_REAL_HOME") or os.path.expanduser("~")
STUBS = ("mind", "tg-send", "herdr", "thought-route", "tabmem", "claude", "handoff")
# Real places a test must never write. Paths under the real home only: this repo is public.
PROTECTED = [os.path.join(REAL_HOME, p) for p in ("mind/feedback", "mind/chase", "mind/inbox", "mind/attention",
                                                  ".local/share/thought-router", ".config/thought-router", ".config/mind")]
# Files the owner's own processes rarely write mid-run; a change here during tests means a test wrote it.
WATCHED = [os.path.join(REAL_HOME, p) for p in ("mind/feedback/pc.jsonl", "mind/chase/pc.json", "mind/attention/events.jsonl")]
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost", "0.0.0.0")


def _real(p):
    return os.path.realpath(os.path.expanduser(p))


PROTECTED_REAL = [_real(p) for p in PROTECTED]


def protected(path):
    try:
        p = _real(path if isinstance(path, str) else os.fsdecode(path))
    except (TypeError, ValueError):
        return False
    return any(p == d or p.startswith(d + os.sep) for d in PROTECTED_REAL)


def fingerprint():
    out = {}
    for f in WATCHED:
        try:
            with open(f, "rb") as fh:
                out[f] = hashlib.sha1(fh.read()).hexdigest()
        except OSError:
            out[f] = None
    return out


def _hook(event, args):
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT))
        if writing and isinstance(path, (str, bytes)) and protected(path):
            raise PermissionError("isolated test tried to write the real %s" % path)
    elif event in ("os.remove", "os.rename", "os.replace", "os.rmdir", "shutil.rmtree", "os.mkdir", "os.truncate"):
        for a in args[:2]:
            if isinstance(a, (str, bytes)) and protected(a):
                raise PermissionError("isolated test tried %s on the real %s" % (event, a))
    elif event == "socket.connect":
        addr = args[1] if len(args) > 1 else None
        host = addr[0] if isinstance(addr, tuple) else addr
        if isinstance(host, str) and host not in LOCAL_HOSTS and not host.startswith("/"):
            raise PermissionError("isolated test tried the network: %s" % (addr,))


def _install():
    tmp = tempfile.mkdtemp(prefix="isolated-tests-")
    home, stubs = os.path.join(tmp, "home"), os.path.join(tmp, "bin")
    os.makedirs(home)
    os.makedirs(stubs)
    calls = os.path.join(tmp, "calls.log")
    for name in STUBS:
        p = os.path.join(stubs, name)
        with open(p, "w") as f:
            f.write('#!/bin/sh\necho "%s $*" >> "%s"\nexit 0\n' % (name, calls))
        os.chmod(p, 0o755)
    real = _real(REAL_HOME) + os.sep
    path = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p and not _real(p).startswith(real)]
    os.environ.update(ISOLATE_REAL_HOME=REAL_HOME, ISOLATED_TEST_HOME=home, ISOLATED_CALLS=calls, HOME=home,
                      PATH=os.pathsep.join([stubs] + path))
    os.environ.setdefault("THOUGHT_ROUTER_HOME", os.path.join(tmp, "thought-router"))
    sys.addaudithook(_hook)
    before = fingerprint()

    def check():
        changed = [f for f, h in fingerprint().items() if h != before.get(f)]
        if changed:
            sys.stderr.write("\nISOLATION BROKEN: a test changed the real %s\n" % ", ".join(changed))
            sys.stderr.flush()
            os._exit(3)
    atexit.register(check)


if not getattr(sys, "_isolated_tests", False):
    sys._isolated_tests = True
    _install()
HOME = os.environ["ISOLATED_TEST_HOME"]
CALLS = os.environ["ISOLATED_CALLS"]
