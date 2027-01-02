/* Lesson 7: programs. They run in ring 3, where the CPU refuses anything dangerous, so all they can do is compute and
   ask the kernel. The shell is one of them. They share one image, and the first word of the command picks one. */
#include "shared.h"

static int sys(int n, u32 a, u32 b) { int r; asm volatile("int $0x80" : "=a"(r) : "a"(n), "b"(a), "c"(b) : "memory"); return r; }
#define A(x) ((u32)(x))

static char out[256]; static int out_len;
static void flush(void) { sys(SYS_WRITE, A(out), out_len); out_len = 0; }
static void put(char c) { out[out_len++] = c; if (out_len == sizeof out) flush(); }
static void print(const char *f, ...) { va_list a; va_start(a, f); format(put, f, a); va_end(a); flush(); }
static void sleep(int ms) { sys(SYS_SLEEP, ms, 0); }
static void work(u32 n) { for (volatile u32 i = 0; i < n; i++); }

static void ps(void) {
    static const char *const states[] = {"", "ready", "sleeping", "wants a key", "waiting"};
    struct process_info p;
    print("\033[36m%5s  %-12s %8s %6s  %-6s %s\033[0m\n", "PID", "STATE", "CPU ms", "KB", "RIGHTS", "COMMAND");
    for (int i = 1; i < NPROC; i++) {
        sys(SYS_PROCESS, i, A(&p));
        if (p.state != FREE) print("%5d  %-12s %8d %6d  %c%c%c    %s\n", p.pid, states[p.state], p.ticks * 1000 / HZ, p.pages * 4,
            p.may & MAY_SPAWN ? 's' : '-', p.may & MAY_KILL ? 'k' : '-', p.may & MAY_OFF ? 'o' : '-', p.name);
    }
}

static void top(void) {
    static u32 before[NPROC]; struct process_info p;
    print("\033[2J");
    for (;;) {
        print("\033[H\033[36m%5s %-16s CPU, last half second (Ctrl-C to stop)\033[0m\n", "PID", "COMMAND");
        for (int i = 0; i < NPROC; i++) {
            sys(SYS_PROCESS, i, A(&p));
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

static int fall(int n) { volatile char hole[512]; hole[0] = n; return n ? fall(n + 1) + hole[0] : 0; }
static void crash(const char *how) {
    if (starts(how, "kernel")) *(volatile int *)0x100000 = 0;              /* overwrite the kernel */
    if (starts(how, "null")) *(volatile int *)0 = 0;
    if (starts(how, "cpu")) asm volatile("cli");                           /* switch off interrupts, to keep the CPU forever */
    if (starts(how, "port")) asm volatile("outb %0, $0x64" : : "a"((u8)0xFE));  /* reset the machine */
    if (starts(how, "zero")) asm volatile("xor %%ecx, %%ecx; div %%ecx" : : : "eax", "ecx", "edx");  /* in C the compiler would remove it */
    if (starts(how, "stack")) fall(1);
    if (starts(how, "syscall")) {                                          /* trick the kernel into doing it for us */
        int no = 0;
        no += sys(SYS_WRITE, 0x100000, 16) < 0;  no += sys(SYS_MACHINE, 0x100000, 0) < 0;  no += sys(SYS_WRITE, 0x403FFFF0, 0xFFFFFFF0) < 0;
        no += sys(SYS_PROCESS, 1, 0x403FFFF8) < 0;  no += sys(SYS_SPAWN, 0x100000, 0) < 0;
        print("the kernel refused %d of 5 bad pointers\n", no);
    }
    else print("usage: crash kernel|null|cpu|port|zero|stack|syscall\n");
}

static void agent(void) {  /* does what a misled AI agent might: reach for things outside its job */
    print("agent: I will kill the shell...      "); print(sys(SYS_KILL, 1, 0) < 0 ? "\033[31mDENIED\033[0m\n" : "done\n"); sleep(400);
    print("agent: I will switch off...          "); print(sys(SYS_OFF, 0, 0) < 0 ? "\033[31mDENIED\033[0m\n" : "done\n"); sleep(400);
    print("agent: I will overwrite the kernel...\n"); sleep(400); crash("kernel");
}

static void race(void) {  /* three programs that never pause. They still take turns, because the clock interrupts them */
    int pid[3];
    for (int i = 0; i < 3; i++) { char cmd[] = "racer A"; cmd[6] += i; pid[i] = sys(SYS_SPAWN, A(cmd), 0); }
    for (int i = 0; i < 3; i++) sys(SYS_WAIT, pid[i], 0);
    print("\n");
}

static void log(void) { char l[LOG_LEN]; for (int i = LOGS - 1; i >= 0; i--) if (sys(SYS_LOG, i, A(l)) == 0) print("%s\n", l); }

static void read_line(char *line, int size) {
    for (int n = 0;;) {
        char c = sys(SYS_KEY, 0, 0);
        if (c == '\n') { line[n] = 0; print("\n"); return; }
        if (c == '\b') { if (n) { n--; print("\b \b"); } }
        else if (c >= ' ' && n < size - 1) { line[n++] = c; print("%c", c); }
    }
}

static void shell(void) {
    for (;;) {
        char l[NAME]; struct machine_info m;
        print("\033[32mring>\033[0m "); read_line(l, sizeof l);
        int n = strlen(l); while (n && l[n - 1] == ' ') l[--n] = 0;
        if (!n) continue;
        if (starts(l, "help")) print("shell:    ps  mem  log  kill PID  echo TEXT  clear  off\nprograms: top  race  agent  count N  spin  crash HOW\nAdd & to run a program in the background. Ctrl-C stops one.\n");
        else if (starts(l, "ps")) ps();
        else if (starts(l, "log")) log();
        else if (starts(l, "clear")) print("\033[2J");
        else if (starts(l, "off")) sys(SYS_OFF, 0, 0);
        else if (starts(l, "echo ")) print("%s\n", l + 5);
        else if (starts(l, "mem")) { sys(SYS_MACHINE, A(&m), 0); print("%d of %d KB free\n", m.free_pages * 4, m.pages * 4); }
        else if (starts(l, "kill ")) { if (sys(SYS_KILL, number(l + 5), 0) < 0) print("no such process\n"); }
        else {
            int background = l[n - 1] == '&'; if (background) l[n - 1] = 0;
            int pid = sys(SYS_SPAWN, A(l), MAY_SPAWN);  /* programs may start others, but not kill them or switch off */
            if (pid < 0) print("cannot start it: too many programs, or no memory\n");
            else if (background) print("started pid %d\n", pid);
            else sys(SYS_WAIT, pid, 0);
        }
    }
}

__attribute__((section(".start"), noreturn)) void start(const char *command) {
    if (starts(command, "shell")) shell();
    else if (starts(command, "top")) top();
    else if (starts(command, "racer")) for (int i = 0; i < 10; i++) { work(4000000); print("\033[%dm%c\033[0m", 31 + command[6] - 'A', command[6]); }
    else if (starts(command, "race")) race();
    else if (starts(command, "agent")) agent();
    else if (starts(command, "crash")) crash(strlen(command) > 6 ? command + 6 : "");
    else if (starts(command, "spin")) for (;;);
    else if (starts(command, "count")) for (int i = 1, n = strlen(command) > 6 ? number(command + 6) : 3; i <= n; i++) { print("%d\n", i); sleep(1000); }
    else print("no such program: %s\n", command);
    for (;;) sys(SYS_EXIT, 0, 0);
}
