"""Boots the kernel in QEMU and types at its shell over the serial port. Run with: make test"""
import pathlib, re, socket, subprocess, threading, time, pytest
HERE = pathlib.Path(__file__).parent

class Machine:
    def __init__(s, mem="64", serial="stdio"):
        ours, theirs = socket.socketpair()
        s.p = subprocess.Popen(["qemu-system-i386", "-kernel", str(HERE / "build/ringos.elf"), "-m", mem, "-display", "none", "-serial", serial, "-no-reboot", "-chardev", f"socket,id=mon,fd={theirs.fileno()}", "-mon", "mon"], pass_fds=[theirs.fileno()],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        s.p.monitor = ours.makefile("w"); theirs.close()
        s.raw = b""; threading.Thread(target=s.read, daemon=True).start(); serial == "none" or s.wait("> ")
    def read(s):
        while b := s.p.stdout.read1(4096): s.raw += b
    @property
    def out(s): return re.sub(r"\x1b(\[\d*([A-Za-z]|$)|$)", "", s.raw.decode(errors="replace")).replace("\r", "")  # without colours, also half-received ones
    def wait(s, text, start=0, t=20):
        end = time.time() + t
        while time.time() < end:
            if text in s.out[start:]: return s.out[start:]
            time.sleep(.02)
        raise AssertionError(f"no {text!r} in:\n{s.out[start:]}")
    def key(s, k): s.p.stdin.write(k.encode()); s.p.stdin.flush()
    def run(s, cmd):
        """Types a command and returns what it printed, up to the next prompt."""
        n = len(s.out); s.key(cmd + "\n"); return s.wait("\nring> ", n).split("\n", 1)[1].rsplit("\nring> ", 1)[0]
    def free(s): return int(re.search(r"(\d+) of", s.run("mem"))[1])

@pytest.fixture
def m():
    m = Machine(); yield m; m.p.kill(); m.p.wait()

def test_it_boots_and_echoes(m): assert "paging" in m.out and m.run("echo hello there") == "hello there"
def test_unknown_program(m): assert "no such program" in m.run("nonsense")
def test_backspace(m): assert m.run("echo abx\x7fc") == "abc"
def test_long_lines_are_cut_not_overflowed(m): assert len(m.run("echo " + "a" * 300)) < 80 and m.run("echo ok") == "ok"

@pytest.mark.parametrize("how,why", [("kernel", "memory it does not own"), ("null", "memory it does not own"), ("cpu", "privileged instruction"), ("zero", "divided by zero"), ("stack", "memory it does not own"), ("port", "privileged instruction")])
def test_a_crashing_program_dies_alone(m, how, why): assert why in m.run("crash " + how) and m.run("echo alive") == "alive"
def test_a_bad_pointer_given_to_the_kernel_is_refused(m): assert "refused 5 of 5" in m.run("crash syscall") and m.run("echo alive") == "alive"

def test_programs_run_at_the_same_time_even_if_they_never_give_up_the_cpu(m):
    out = re.sub(r"[^ABC]", "", m.run("race")); assert sorted(set(out)) == list("ABC") and len(out) == 30 and out.index("C") < out.rindex("A"), out
def test_a_busy_background_program_does_not_stop_the_shell_and_can_be_killed(m):
    m.run("spin &"); ps = m.run("ps"); pid = re.search(r"(\d+)\s.*spin", ps)[1]; assert "shell" in ps
    m.run("kill " + pid); assert "spin" not in m.run("ps")
def test_ctrl_c_stops_the_foreground_program(m):
    n = len(m.out); m.key("spin\n"); time.sleep(.5); m.key("\x03"); m.wait("\nring> ", n); assert "spin" not in m.run("ps")
def test_top_shows_two_busy_programs_sharing_the_cpu(m):
    m.run("spin &"); m.run("spin &"); n = len(m.out); m.key("top\n"); time.sleep(2.5); m.key("\x03"); last = m.wait("\nring> ", n).split("CPU, last")[-1]
    shares = [int(x) for x in re.findall(r"spin .*?(\d+)%", last)]; assert len(shares) == 2 and all(30 <= x <= 60 for x in shares), last
def test_a_program_cannot_kill_others_or_switch_off(m):
    out = m.run("agent"); assert out.count("DENIED") == 2 and "memory it does not own" in out
    log = m.run("log"); assert "denied kill" in log and "denied off" in log and "shell" in m.run("ps")
def test_memory_comes_back(m):
    before = m.free()
    for c in ("crash kernel", "race", "crash stack", "count 1", "nonsense"): m.run(c)
    assert m.free() == before
def test_too_many_programs_are_refused(m):
    for _ in range(20): out = m.run("spin &")
    assert "cannot start" in out and m.run("echo alive") == "alive"
def test_a_killed_shell_is_restarted(m):
    n = len(m.out); m.key("kill 1\n"); m.wait("\nring> ", n); assert m.run("echo back") == "back"
def test_little_memory_is_enough_and_running_out_is_survived():
    m = Machine("2")
    try:
        for _ in range(20): out = m.run("spin &")
        assert "cannot start" in out and m.run("echo alive") == "alive"
    finally: m.p.kill(); m.p.wait()
def test_a_shell_killed_while_others_run_comes_back_too(m):
    m.run("spin &"); ps = m.run("ps"); n = len(m.out); m.key("kill " + re.search(r"(\d+) .*shell", ps)[1] + "\n"); m.wait("\nring> ", n)
    ps = m.run("ps"); assert "spin" in ps and "shell" in ps
def test_the_real_keyboard_works():
    m = Machine()
    try:
        for k in "e c h o spc shift-h i 2 backspace ret".split(): m.p.monitor.write(f"sendkey {k}\n"); m.p.monitor.flush(); time.sleep(.15)
        m.wait("\nHi\n")
    finally: m.p.kill(); m.p.wait()
def test_it_works_without_a_serial_port():
    m = Machine(serial="none"); time.sleep(1.5)
    try:
        for k in "o f f ret".split(): m.p.monitor.write(f"sendkey {k}\n"); m.p.monitor.flush(); time.sleep(.15)
        assert m.p.wait(5) == 0
    finally: m.p.kill(); m.p.wait()
def test_off(m): m.key("off\n"); assert m.p.wait(10) == 0
