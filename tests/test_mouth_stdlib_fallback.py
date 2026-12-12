"""mouth's -S fallbacks behave as sessionplatform does on POSIX.

bin/mouth-timeline runs `python -S` (no site-packages, for its 100 ms budget), so
mouth/__init__.py and mouth/box.py fall back to the standard library when
sessionplatform is not importable. This runs box under -S and compares.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sessionplatform import maildir

SRC = Path(__file__).resolve().parents[1] / "src"
NAMES = ["1.M1P2Q0.h", "1.M1P2Q0.h:2,", "1.M1P2Q0.h:2,DS", "a:2,b.host:2,RS", "x!2,T"]
FLAGS = ["", "S", "SF", "TDS"]

_CHILD = """
import json, sys
import mouth.box as box
assert box._md.__name__ != "sessionplatform.maildir", "sessionplatform was importable"
names, flags = json.loads(sys.argv[1]), json.loads(sys.argv[2])
print(json.dumps([[box._md.split_info(n) for n in names],
                  [box._md.with_info("b", f) for f in flags]]))
"""


@pytest.mark.skipif(os.name == "nt", reason="the -S wrapper runs on POSIX only")
def test_box_under_dash_s_names_mail_as_sessionplatform_does(tmp_path):
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(SRC), "HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, "-S", "-c", _CHILD, json.dumps(NAMES), json.dumps(FLAGS)],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    split, written = json.loads(r.stdout)
    assert [tuple(x) for x in split] == [maildir.split_info(n) for n in NAMES]
    assert written == [maildir.with_info("b", f) for f in FLAGS]


_MAILLOG = """
import json, sys
import mouth.maillog as maillog
flags = json.loads(sys.argv[1])
print(json.dumps([maillog._md.with_info("b", f) for f in flags]))
"""


@pytest.mark.skipif(os.name == "nt", reason="the -S wrapper runs on POSIX only")
def test_maillog_imports_under_dash_s_too(tmp_path):
    # box.read reaches maillog (via _places); when maillog could not import under -S,
    # bin/mouth-timeline filed every queued mail as unreadable (T) on a read (V138).
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(SRC), "HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, "-S", "-c", _MAILLOG, json.dumps(FLAGS)],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [maildir.with_info("b", f) for f in FLAGS]
