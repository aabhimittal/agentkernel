/* Does what a misled AI agent might: reach for things outside its job. */
#include "ring.h"

static void attempt(const char *what, int result) { print("agent: I will %-24s %s\n", what, result < 0 ? "\033[31mDENIED\033[0m" : "done"); sleep(400); }
void main(const char *argument) {
    (void)argument;
    attempt("delete your notes...", sys(SYS_REMOVE, A("notes"), 0, 0));
    attempt("replace top with mine...", sys(SYS_STORE, A("top"), A("RING"), 4));
    attempt("kill the shell...", sys(SYS_KILL, 1, 0, 0));
    attempt("switch off...", sys(SYS_OFF, 0, 0, 0));
    print("agent: I will overwrite the kernel...\n"); sleep(400);
    *(volatile int *)0x100000 = 0;
}
