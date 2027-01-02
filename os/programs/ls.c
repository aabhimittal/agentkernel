#include "ring.h"

void main(const char *argument) {
    (void)argument; struct file_info f; struct machine_info m; sys(SYS_MACHINE, A(&m), 0, 0);
    for (int i = 0; sys(SYS_FILE, i, A(&f), 0) == 0; i++) if (f.name[0]) print("%-20s %6d%s\n", f.name, f.size, f.locked ? "  locked" : "");
    print("\033[36m%d KB free, %s\033[0m\n", m.free_blocks * BLOCK / 1024, m.on_disk ? "on disk" : "in memory until power off");
}
