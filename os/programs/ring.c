/* Lesson 9: programs. They run in ring 3, where the CPU refuses anything dangerous, so all they can do is compute and
   ask the kernel. Each one is a file on the disk, and the kernel starts it here. */
#include "ring.h"

static char out[256]; static int out_len;
static void flush(void) { sys(SYS_WRITE, A(out), out_len, 0); out_len = 0; }
static void put(char c) { out[out_len++] = c; if (out_len == sizeof out) flush(); }
void print(const char *f, ...) { va_list a; va_start(a, f); format(put, f, a); va_end(a); flush(); }
void sleep(int ms) { sys(SYS_SLEEP, ms, 0, 0); }
void work(u32 n) { for (volatile u32 i = 0; i < n; i++); }

void start(const char *command) {
    while (*command && *command != ' ') command++;
    while (*command == ' ') command++;
    main(command);
    for (;;) sys(SYS_EXIT, 0, 0, 0);
}
