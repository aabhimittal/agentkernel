"""Types a demo at the real (emulated) keyboard and films the screen into a 4:5 video. Needs ffmpeg. Run with: make video, or make video-files"""
import pathlib, shutil, socket, subprocess, sys, tempfile, threading, time
HERE, FPS = pathlib.Path(__file__).parent, 10
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
BASICS = [  # title, what it teaches, what to type, seconds to hold
    ("An OS kernel from scratch", "No Linux underneath. It sets up memory,\ninterrupts and processes by itself,\nfrom the first instruction after boot.", "", 4),
    ("The shell is just a program", "It runs in ring 3, where the CPU refuses\nanything dangerous. Even printing a letter\nis a request to the kernel: a system call.", "ps", 4),
    ("One CPU, three programs", "None of them ever pauses. 100 times a\nsecond the clock interrupts, and the kernel\nswitches to the next. That is multitasking.", "race", 4),
    ("A crash stays contained", "This program writes over the kernel. That\nmemory is marked kernel-only, so the CPU\nstops it, and only this program ends.", "crash kernel", 4),
    ("A misbehaving agent", "The first four need rights it was never\ngiven. Writing over the kernel is stopped\nby the CPU itself.", "agent", 4),
    ("The kernel keeps a diary", "Everything it refused, and every program\nit stopped.", "log", 4),
    ("Who is using the CPU?", "Two busy programs get half each.\nThe monitor itself needs almost nothing.", "clear\nspin &\nspin &\ntop", 5),
]
RESTART = "\0"
FILES = [
    ("Files that survive", "Until now everything lived in memory.\nThis kernel has its own disk driver\nand its own file system.", "", 4),
    ("Every program is a file", "top, race and even ls are files on the\ndisk. The kernel reads one into memory\nand starts it in its own address space.", "ls", 4.5),
    ("Write one", "The disk only knows numbered blocks.\nA name, a size and a chain of blocks:\nthat is all a file is.", "echo remember me > note\ncat note", 4),
    ("Delete a command", "Nothing special about ls or count.\nRemove the file and the command is gone.", "rm count\ncount 3", 4),
    ("Agents cannot touch them", "A program has only the rights it was\ngiven. Changing files is not one of them.", "agent", 4.5),
    ("Now switch it off and on", "All memory is lost. The note is not.\nEven a power cut in the middle of a write\nleaves the old file or the new one.", RESTART + "cat note", 5),
]
KEYS = {">": "shift-dot", " ": "spc", "\n": "ret", "&": "shift-7", ".": "dot"}

def main(out, scenes):
    ours, theirs = socket.socketpair(); tmp = pathlib.Path(tempfile.mkdtemp())
    shutil.copy(HERE / "build/fresh.img", tmp / "disk")
    q = subprocess.Popen(["qemu-system-i386", "-kernel", str(HERE / "build/ringos.elf"), "-m", "64", "-display", "none", "-serial", "none", "-drive", f"file={tmp}/disk,format=raw,if=ide",
                          "-chardev", f"socket,id=mon,fd={theirs.fileno()}", "-mon", "mon"], pass_fds=[theirs.fileno()])
    lock, done, n = threading.Lock(), threading.Event(), 0
    threading.Thread(target=lambda: [None for _ in iter(lambda: ours.recv(65536), b"")], daemon=True).start()
    def say(x):
        with lock: ours.sendall(x.encode() + b"\n")
    def film():
        nonlocal n; start = time.time()
        while not done.is_set(): say(f"screendump {tmp}/{n:05}.ppm"); n += 1; time.sleep(max(0, start + n / FPS - time.time()))
    time.sleep(1); camera = threading.Thread(target=film); camera.start(); cuts = []
    for title, lesson, typed, hold in scenes:
        cuts.append(n); time.sleep(1.5 if typed else 0)
        if typed.startswith(RESTART): say("system_reset"); time.sleep(3); typed = typed[1:]
        for c in typed + "\n" * bool(typed): say("sendkey " + KEYS.get(c, c)); time.sleep(.5 if c == "\n" else .09)
        time.sleep(hold)
    done.set(); camera.join(); time.sleep(.3); q.kill(); q.wait(); cuts.append(n)
    look = ["scale=1080:600:flags=lanczos", "pad=1080:1350:0:330:color=0x0b1020"]
    for i, (title, lesson, _, _) in enumerate(scenes):
        for what, size, y, colour, text in (("t", 62, 150, "white", title), ("l", 34, 1010, "0xb8c4e0", lesson)):
            f = tmp / f"{what}{i}"; f.write_text(text)
            look.append(f"drawtext=fontfile={FONT}:textfile={f}:fontsize={size}:fontcolor={colour}:x=(w-text_w)/2:y={y}:line_spacing=16:enable='between(n,{cuts[i]},{cuts[i + 1] - 1})'")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", f"{tmp}/%05d.ppm", "-vf", ",".join(look), "-r", "30", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out], check=True)
    for f in tmp.iterdir(): f.unlink()
    tmp.rmdir(); print(out, [round(c / FPS, 1) for c in cuts])
main(sys.argv[1], FILES if "files" in sys.argv[1] else BASICS)
