/* Three programs that never pause. They still take turns, because the clock interrupts them. */
#include "ring.h"

void main(const char *argument) {
    (void)argument; int pid[3];
    for (int i = 0; i < 3; i++) { char cmd[] = "racer A"; cmd[6] += i; pid[i] = sys(SYS_SPAWN, A(cmd), 0, 0); }
    for (int i = 0; i < 3; i++) sys(SYS_WAIT, pid[i], 0, 0);
    print("\n");
}
