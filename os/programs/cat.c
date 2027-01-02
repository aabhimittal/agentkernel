#include "ring.h"

void main(const char *name) {
    static char part[BLOCK]; int n;
    for (u32 at = 0; (n = sys(SYS_READ, A(name), A(part), at)) > 0; at += n)
        for (int i = 0; i < n; i++) print("%c", part[i] == '\n' || (part[i] >= ' ' && part[i] <= '~') ? part[i] : '.');  /* a file must not control your terminal */
    if (n < 0) print(n == NO_FILE ? "no such file\n" : "the disk failed\n");
}
