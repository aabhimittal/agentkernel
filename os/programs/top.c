/* Who is using the CPU. */
#include "ring.h"

void main(const char *argument) {
    (void)argument; static u32 before[NPROC]; struct process_info p;
    print("\033[2J");
    for (;;) {
        print("\033[H\033[36m%5s %-16s CPU, last half second (Ctrl-C to stop)\033[0m\n", "PID", "COMMAND");
        for (int i = 0; i < NPROC; i++) {
            sys(SYS_PROCESS, i, A(&p), 0);
            u32 used = p.ticks - before[i]; before[i] = p.ticks;
            if (used > HZ / 2) used = HZ / 2;
            if (p.state == FREE) { print("%78s\n", ""); continue; }
            p.name[15] = 0; print("%5d %-16s \033[33m", p.pid, p.name);
            for (u32 j = 0; j < HZ / 2; j++) print("%c", j < used ? '#' : ' ');
            print("\033[0m%4d%%\n", used * 200 / HZ);
        }
        sleep(500 - 1000 / HZ);  /* a sleep ends on the tick after, so this is half a second */
    }
}
