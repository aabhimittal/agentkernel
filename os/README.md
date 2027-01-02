# RingOS

A small 32-bit x86 kernel to learn from: about 900 lines, no libraries, no Linux underneath. It has memory protection,
preemptive multitasking, system calls, a file system on a real disk, and a shell that is an ordinary program.

    sudo apt install gcc make qemu-system-x86       # Linux or WSL
    make run         # opens a window. Your files are kept in disk.img
    make terminal    # or stay in this terminal (Ctrl-A then X to leave)
    make test        # boots it and types at the shell; needs pytest
    make iso         # a bootable CD image; needs grub-pc-bin, xorriso and mtools
    make video       # films the demo (make video-files for the file system); needs ffmpeg and the DejaVu fonts

Type `help` inside. Read the files in this order; each starts with what it teaches:

| | File | Idea |
|---|---|---|
| 1 | `boot.S` | The first instructions, and how an interrupt saves a program |
| 2 | `screen.c` | The screen is memory |
| 3 | `memory.c` | Pages, and why two programs can use the same address |
| 4 | `interrupts.c` | The only way into the kernel |
| 5, 6 | `process.c` | Switching programs, and system calls that trust nothing |
| 7 | `disk.c` | Asking a disk for 512 bytes |
| 8 | `files.c` | What a file is, and how to survive a power cut |
| 9 | `programs/` | Life in ring 3: the shell, and programs that misbehave |

It shares agentkernel's rules: a program gets no more rights than its parent, refusals are logged, and the kernel checks
every request itself. There is no network or second CPU yet, and it has only been run in QEMU.

**Files.** Up to 64 of them on a 256 KB disk, without folders. A change is written to unused blocks first, and one block
of the directory then switches over to it. A test replays every step of a few changes and checks that the old or the new
file is always there, assuming that a disk writes a 512-byte block whole. RingOS never writes to a disk without its own
undamaged label, so a PC's own drive is safe; it then works on a copy in memory. `mkfs.py` reads and writes the format.

**Add a program:** write `programs/hello.c` like `programs/count.c`, add `hello` to `PROGRAMS` in the `Makefile`, and run
`make run`.
