"""Boots the kernel in QEMU and types at its shell over the serial port. Run with: make test"""
import pathlib, re, shutil, socket, struct, subprocess, threading, time, pytest
import mkfs
HERE = pathlib.Path(__file__).parent

def drive(disk): return ["-drive", f"file={disk},format=raw,if=ide"] if isinstance(disk, pathlib.Path) else disk

class Machine:
    def __init__(s, mem="64", serial="stdio", disk=()):
        ours, theirs = socket.socketpair()
        s.p = subprocess.Popen(["qemu-system-i386", "-kernel", str(HERE / "build/ringos.elf"), "-m", mem, "-display", "none", *drive(disk), "-serial", serial, "-no-reboot", "-chardev", f"socket,id=mon,fd={theirs.fileno()}", "-mon", "mon"], pass_fds=[theirs.fileno()],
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
        n = len(s.out); s.key(cmd + "\n"); return s.wait("\nring> ", n).rsplit("\nring> ", 1)[0].partition("\n")[2]
    def off(s): s.key("off\n"); assert s.p.wait(10) == 0
    def free(s): return int(re.search(r"(\d+) of", s.run("mem"))[1])

@pytest.fixture
def m():
    m = Machine(); yield m; m.p.kill(); m.p.wait()

def test_it_boots_and_echoes(m): assert "paging" in m.out and m.run("echo hello there") == "hello there"
def test_unknown_program(m): assert "no such program" in m.run("nonsense")
def test_backspace(m): assert m.run("echo abx\x7fc") == "abc"
def test_long_lines_are_cut_not_overflowed(m): assert len(m.run("echo " + "a" * 300)) < 80 and m.run("echo ok") == "ok"
def test_pasting_many_commands_loses_nothing(m):
    n = len(m.out); m.key("".join(f"echo line {i}\n" for i in range(200)) + "echo done\n"); out = m.wait("\ndone\n", n)
    assert re.findall(r"^line (\d+)$", out, re.M) == [str(i) for i in range(200)]
def test_ctrl_c_works_however_much_was_typed(m):
    n = len(m.out); m.key("spin\n"); time.sleep(.3); m.key("x" * 500); time.sleep(.3); m.key("\x03"); assert "^C" in m.wait("ring> ", n + 5)

@pytest.mark.parametrize("how,why", [("kernel", "memory it does not own"), ("null", "memory it does not own"), ("cpu", "privileged instruction"), ("zero", "divided by zero"), ("stack", "memory it does not own"), ("port", "privileged instruction")])
def test_a_crashing_program_dies_alone(m, how, why): assert why in m.run("crash " + how) and m.run("echo alive") == "alive"
def test_a_bad_pointer_given_to_the_kernel_is_refused(m): assert "refused 9 of 9" in m.run("crash syscall") and m.run("echo alive") == "alive"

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
    out = m.run("agent"); assert out.count("DENIED") == 4 and "memory it does not own" in out
    log = m.run("log"); assert "denied delete" in log and "denied write" in log and "denied kill" in log and "denied off" in log and "shell" in m.run("ps")
def test_memory_comes_back(m):
    before = m.free()
    for c in ("crash kernel", "race", "crash stack", "count 1", "nonsense", "echo x > y", "rm y", "cat notes", "notes"): m.run(c)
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

@pytest.fixture
def disk(tmp_path): shutil.copy(HERE / "build/fresh.img", tmp_path / "d"); return tmp_path / "d"
@pytest.fixture
def boot(disk):
    running = []
    def start(d=disk, **k): running.append(Machine(disk=d, **k)); return running[-1]
    yield start
    for m in running: m.p.kill(); m.p.wait()

def test_files_survive_a_restart(boot, disk):
    m = boot(); assert "on disk" in m.out
    m.run("echo remember me > note"); m.run("cp top top2"); m.run("rm count"); m.off()
    m = boot(); assert m.run("cat note") == "remember me"
    ls = m.run("ls"); assert "note" in ls and "top2" in ls and "count" not in ls
    assert "no such program" in m.run("count 1"); m.off()
    f = mkfs.load(disk.read_bytes()); assert f["note"].data == b"remember me\n" and f["top2"].data == f["top"].data and len(f["top"].data) > 1024
def test_without_a_disk_files_work_until_power_off(m):
    assert "copy in memory" in m.out; m.run("echo hi > note"); assert m.run("cat note") == "hi" and "note" in m.run("ls")
def test_a_file_can_be_replaced_and_removed(m):
    m.run("echo one > f"); m.run("echo two > f"); assert m.run("cat f") == "two" and m.run("ls").count("\nf ") == 1
    m.run("rm f"); assert "no such file" in m.run("cat f") and "no such file" in m.run("rm f")
def test_a_copied_program_runs(m): m.run("cp race again"); assert len(re.sub("[^ABC]", "", m.run("again"))) == 30
def test_only_programs_can_be_run(m): assert "not a program" in m.run("notes"); m.run("echo RING > fake"); assert "not a program" in m.run("fake")
def test_garbage_that_claims_to_be_a_program_dies_alone(boot, disk):
    files = mkfs.load(disk.read_bytes()); files["junk"] = mkfs.File(b"RING" + struct.pack("<I", 0x40000008) + b"\xff" * 100); files["wild"] = mkfs.File(b"RING" + struct.pack("<I", 0x100000)); disk.write_bytes(mkfs.make(files))
    m = boot(); assert "killed" in m.run("junk") and "killed" in m.run("wild") and m.run("echo alive") == "alive"
def test_the_shell_file_is_locked(m):
    for c in ("rm shell", "echo x > shell", "cp top shell"): assert "locked" in m.run(c)
@pytest.mark.parametrize("name", ["a" * 20, "a b"])
def test_bad_names(m, name): assert "name" in m.run(f"echo x > {name}") and m.run("echo ok") == "ok"
def test_a_full_disk_says_so_and_keeps_every_file(boot, disk):
    files = mkfs.load(disk.read_bytes()); files["big"] = mkfs.File(bytes(range(256)) * 62); disk.write_bytes(mkfs.make(files)); m = boot()
    out = [m.run(f"cp big b{i}") for i in range(20)]; assert "full" in out[-1] and out[0] == ""
    m.run("rm b0"); assert m.run("cp big again") == ""; m.off()
    now = mkfs.load(disk.read_bytes()); assert now["again"].data == files["big"].data and all(now[n].data == files[n].data for n in files)
def test_a_full_directory_says_so(m):
    for i in range(70): out = m.run(f"echo {i} > f{i}")
    assert "full" in out and m.run("cat f3") == "3"

def test_a_disk_that_is_not_ours_is_never_written(boot, disk):
    ours = disk.read_bytes(); cut = bytearray(ours); struct.pack_into("<H", cut, 512 * mkfs.DIR + 24, 5)  # a file that starts inside the directory
    for name, data in {"blank": bytes(len(ours)), "other": b"\xeb\x3c\x90MSDOS5.0" + bytes(range(256)) * 1024, "damaged": bytes(cut), "short": ours[:4096]}.items():
        d = disk.with_name(name); d.write_bytes(data.ljust((len(data) + 511) // 512 * 512, b"\0")); before = d.read_bytes()
        m = boot(d); assert "copy in memory" in m.out, name; m.run("echo x > y"); assert m.run("cat y") == "x"; m.off(); assert d.read_bytes() == before, name

def test_a_power_cut_at_any_moment_leaves_the_old_file_or_the_new_one(boot, disk, tmp_path):
    files = mkfs.load(disk.read_bytes()); a, b = b"A" * 2000, b"B" * 1500; files.update(a=mkfs.File(a), b=mkfs.File(b), c=mkfs.File(a)); disk.write_bytes(mkfs.make(files))
    base = disk.read_bytes(); log = tmp_path / "log"; log.touch()
    m = boot(["-blockdev", f"driver=file,filename={disk},node-name=f", "-blockdev", f"driver=file,filename={log},node-name=l", "-blockdev", "driver=blklogwrites,node-name=d,file=f,log=l", "-device", "ide-hd,drive=d,bus=ide.0,unit=0"])
    for c in ("cp b c", "cp a c", "rm b", "cp a d"): assert m.run(c) == ""
    m.off(); raw = log.read_bytes(); count, size = struct.unpack_from("<QI", raw, 16); at, writes = size, []
    for _ in range(count):
        where, n, flags, _ = struct.unpack_from("<4Q", raw, at); at += size
        if n and not flags & 4: writes.append((where * size, raw[at:at + n * size])); at += n * size
    assert len(writes) > 15; image = bytearray(base); seen = set()
    for where, data in [(0, b"")] + writes:
        image[where:where + len(data)] = data; now = mkfs.load(bytes(image)); seen.add((now["c"].data[:1], "b" in now, "d" in now))
        assert now["c"].data in (a, b) and now["a"].data == a and now.get("b", files["b"]).data == b and now.get("d", files["a"]).data == a and now["shell"].data == files["shell"].data
    assert len(seen) == 4, seen  # every step was really seen

def test_rebuilding_the_disk_keeps_your_files(disk, tmp_path):
    mine = mkfs.load(disk.read_bytes()); mine.update(mine=mkfs.File(b"x"), notes=mkfs.File(b"my notes")); disk.write_bytes(mkfs.make(mine)); (tmp_path / "top").write_bytes(b"RINGnew")
    subprocess.run(["python3", str(HERE / "mkfs.py"), str(disk), str(tmp_path / "top"), str(HERE / "programs/notes")], check=True); now = mkfs.load(disk.read_bytes()); assert now["mine"].data == b"x" and now["top"].data == b"RINGnew" and now["notes"].data == b"my notes" and now["shell"].locked

def test_after_a_disk_error_nothing_more_is_changed(boot, disk):
    before = disk.read_bytes()
    m = boot(["-blockdev", f"driver=file,filename={disk},node-name=f", "-blockdev", '{"driver":"blkdebug","node-name":"d","image":"f","inject-error":[{"event":"none","iotype":"flush","once":true}]}', "-device", "ide-hd,drive=d,bus=ide.0,unit=0"])
    assert "on disk" in m.out
    for c in ("echo x > a", "echo x > a", "rm notes"): assert "disk failed" in m.run(c), c
    assert "This is a file" in m.run("cat notes"); m.off(); assert mkfs.load(disk.read_bytes()) == mkfs.load(before)
