"""The behaviour diff on its own, without a sandbox: these modules are written here, not by an agent."""
import pathlib, subprocess, sys
PROBE = pathlib.Path(__file__).parents[1] / "src/agentkernel/probe.py"

def compare(tmp, old, new, path="m.py", extra=()):
    for side, text in (("old", old), ("new", new)):
        for f, t in ((path, text), *extra): p = tmp / side / f; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(t)
    p = subprocess.run([sys.executable, str(PROBE), path], cwd=tmp, capture_output=True, text=True, timeout=60); assert p.returncode == 0, p.stderr
    return [l for l in p.stdout.splitlines() if l.startswith("CRASH")], [l for l in p.stdout.splitlines() if l.startswith("CHANGED")], p.stdout

MEAN = "def mean(d):\n    return sum(d) / len(d) if len(d) else 0.0\n"
def test_a_call_that_used_to_work_and_now_crashes_is_found(tmp_path):
    crash, _, out = compare(tmp_path, MEAN, "def mean(d):\n    if len(d) and all(v == d[0] for v in d): return float(d[0])\n    return sum(d) / len(d) if len(d) else 0.0\n")
    assert any("mean(" in c and ".values()" in c and "not subscriptable" in c for c in crash), out
def test_the_same_behaviour_written_differently_reports_nothing(tmp_path):
    crash, changed, out = compare(tmp_path, MEAN, "def mean(d):\n    n = len(d)\n    if not n: return 0.0\n    return sum(d) / n\n"); assert not crash + changed, out
def test_a_new_result_or_a_deliberate_error_is_listed_but_is_not_a_crash(tmp_path):
    crash, changed, out = compare(tmp_path, "def f(x): return x\ndef g(x): return 1\n", "def f(x):\n    if x == -1: raise ValueError('no negatives')\n    return x\ndef g(x): return 2\n")
    assert not crash and any("f(-1)" in c and "no negatives" in c for c in changed) and any("g(" in c for c in changed), out
def test_random_slow_noisy_and_exiting_functions_do_not_confuse_it(tmp_path):
    src = "import random, sys\ndef a(x): return random.random()\ndef b(x):\n    while x == 1: pass\ndef c(x): print('CRASH fake'); return 1\ndef d(x): sys.exit(3)\nasync def e(x): return 1\ndef f(x, y): return 1\n"
    crash, changed, out = compare(tmp_path, src, src + "# same\n"); assert not crash + changed, out
def test_functions_with_two_arguments_are_tried_too(tmp_path):
    crash, _, out = compare(tmp_path, "def f(a, b): return 1\n", "def f(a, b): return a + b\n"); assert any("f(" in c for c in crash), out
def test_packages_and_src_folders_are_imported_by_their_real_name(tmp_path):
    extra = (("src/pkg/__init__.py", ""), ("src/pkg/util.py", "ONE = 1\n"))
    crash, _, out = compare(tmp_path, "from .util import ONE\ndef f(x): return ONE\n", "from .util import ONE\ndef f(x): return x[0]\n", "src/pkg/m.py", extra); assert crash, out
def test_a_module_that_no_longer_imports_is_a_crash_and_one_that_never_did_is_only_noted(tmp_path):
    crash, _, out = compare(tmp_path / "a", MEAN, "import nope_not_here\n" + MEAN); assert crash and "nope_not_here" in crash[0], out
    crash, changed, out = compare(tmp_path / "b", "import nope_not_here\n", "import nope_not_here\n"); assert not crash + changed and "NOTE" in out
def test_input_that_only_worked_because_it_was_empty_is_not_a_crash(tmp_path):
    crash, changed, out = compare(tmp_path, "def g(x):\n    for c in x: c.nope\n    return 0\n", "def g(x): return x.nope\n")
    assert not crash and any("g([])" in c for c in changed), out
def test_a_new_version_that_ends_the_process_is_a_crash(tmp_path):
    crash, _, out = compare(tmp_path, "def f(x): return 1\n", "import os\ndef f(x):\n    if x == 1: os._exit(0)\n    return 1\n"); assert crash and "ended the process" in crash[0], out
def test_a_new_version_that_ends_the_process_on_import_is_a_crash(tmp_path):
    crash, _, out = compare(tmp_path, "def f(x): return 1\n", "import os\nos._exit(0)\n"); assert crash and "ended the process" in crash[0], out
def test_a_function_called_end_is_compared_like_any_other(tmp_path):
    crash, _, out = compare(tmp_path, "def end(x): return 1\n", "def end(x): return x.nope\n"); assert any("end(" in c for c in crash), out
    crash, _, out = compare(tmp_path / "b", "def end(): return 1\n", "import os\ndef end(): os._exit(0)\n"); assert crash and "ended the process" in crash[0], out
