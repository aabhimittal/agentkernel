# RingOS

A small 32-bit x86 kernel to learn from: under 700 lines, no libraries, no Linux underneath. It has memory protection,
preemptive multitasking, system calls and a shell that is an ordinary program.

    sudo apt install gcc make qemu-system-x86       # Linux or WSL
    make run         # opens a window
    make terminal    # or stay in this terminal (Ctrl-A then X to leave)
    make test        # boots it and types at the shell; needs pytest
    make iso         # a bootable CD image; needs grub-pc-bin, xorriso and mtools
    make video       # films the demo; needs ffmpeg and the DejaVu fonts

Type `help` inside. Read the files in this order; each starts with what it teaches:

| | File | Idea |
|---|---|---|
| 1 | `boot.S` | The first instructions, and how an interrupt saves a program |
| 2 | `screen.c` | The screen is memory |
| 3 | `memory.c` | Pages, and why two programs can use the same address |
| 4 | `interrupts.c` | The only way into the kernel |
| 5, 6 | `process.c` | Switching programs, and system calls that trust nothing |
| 7 | `programs.c` | Life in ring 3: the shell, and programs that misbehave |

It shares agentkernel's rules: a program gets no more rights than its parent, refusals are logged, and the kernel checks
every request itself. There are no files, disk, network or second CPU yet, and it has only been run in QEMU.
