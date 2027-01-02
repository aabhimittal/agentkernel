/* The shell: read a line, do it or start a program, repeat. What it does itself needs rights that programs do not get. */
#include "ring.h"

static void ps(void) {
    static const char *const states[] = {"", "ready", "sleeping", "wants a key", "waiting"};
    struct process_info p;
    print("\033[36m%5s  %-12s %8s %6s  %-6s %s\033[0m\n", "PID", "STATE", "CPU ms", "KB", "RIGHTS", "COMMAND");
    for (int i = 1; i < NPROC; i++) {
        sys(SYS_PROCESS, i, A(&p), 0);
        if (p.state != FREE) print("%5d  %-12s %8d %6d  %c%c%c%c   %s\n", p.pid, states[p.state], p.ticks * 1000 / HZ, p.pages * 4,
            p.may & MAY_SPAWN ? 's' : '-', p.may & MAY_KILL ? 'k' : '-', p.may & MAY_OFF ? 'o' : '-', p.may & MAY_CHANGE_FILES ? 'f' : '-', p.name);
    }
}

static void log(void) { char l[LOG_LEN]; for (int i = LOGS - 1; i >= 0; i--) if (sys(SYS_LOG, i, A(l), 0) == 0) print("%s\n", l); }

static void read_line(char *line, int size) {
    for (int n = 0;;) {
        char c = sys(SYS_KEY, 0, 0, 0);
        if (c == '\n') { line[n] = 0; print("\n"); return; }
        if (c == '\b') { if (n) { n--; print("\b \b"); } }
        else if (c >= ' ' && n < size - 1) { line[n++] = c; print("%c", c); }
    }
}

static void explain(int code) {
    static const char *const why[] = {"", "too many programs, or no memory", "no such file", "not a program", "a name is 1 to 19 characters without spaces", "it is locked", "the disk is full", "the disk failed", "not allowed"};
    if (code < 0) print("%s\n", why[-code]);
}

static void copy(char *from) {
    static char data[16384 + BLOCK]; int n; u32 size = 0; char *to = from;  /* shortcut: 16 KB at most, copy in parts when files can grow */
    while (*to && *to != ' ') to++;
    if (*to) *to++ = 0;
    while ((n = sys(SYS_READ, A(from), A(data + size), size)) > 0) if ((size += n) > 16384) { print("too big to copy\n"); return; }
    explain(n < 0 ? n : sys(SYS_STORE, A(to), A(data), size));
}

static void echo(char *l) {  /* echo TEXT, or echo TEXT > FILE */
    int at = strlen(l); while (at && !starts(l + at, " > ")) at--;
    if (!at) { print("%s\n", l); return; }
    l[at] = '\n'; explain(sys(SYS_STORE, A(l + at + 3), A(l), at + 1));
}

void main(const char *argument) {
    (void)argument;
    for (;;) {
        char l[NAME]; struct machine_info m;
        print("\033[32mring>\033[0m "); read_line(l, sizeof l);
        int n = strlen(l); while (n && l[n - 1] == ' ') l[--n] = 0;
        if (!n) continue;
        if (same(l, "help")) print("shell:    ps  mem  log  kill PID  clear  off  echo TEXT [> FILE]  cp FROM TO  rm FILE\nprograms: ls  cat FILE  top  race  agent  count N  spin  crash HOW\nAdd & to run a program in the background. Ctrl-C stops one.\n");
        else if (same(l, "ps")) ps();
        else if (same(l, "log")) log();
        else if (same(l, "clear")) print("\033[2J");
        else if (same(l, "off")) sys(SYS_OFF, 0, 0, 0);
        else if (starts(l, "echo ")) echo(l + 5);
        else if (starts(l, "cp ")) copy(l + 3);
        else if (starts(l, "rm ")) explain(sys(SYS_REMOVE, A(l + 3), 0, 0));
        else if (same(l, "mem")) { sys(SYS_MACHINE, A(&m), 0, 0); print("%d of %d KB free\n", m.free_pages * 4, m.pages * 4); }
        else if (starts(l, "kill ")) { if (sys(SYS_KILL, number(l + 5), 0, 0) < 0) print("no such process\n"); }
        else {
            int background = l[n - 1] == '&'; if (background) l[n - 1] = 0;
            int pid = sys(SYS_SPAWN, A(l), MAY_SPAWN, 0);  /* programs may start others, but not kill them, change files or switch off */
            if (pid < 0) { print("cannot start %s: ", l); if (pid == NO_FILE) print("no such program\n"); else explain(pid); }
            else if (background) print("started pid %d\n", pid);
            else sys(SYS_WAIT, pid, 0, 0);
        }
    }
}
