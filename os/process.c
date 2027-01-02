/* Lesson 5: processes. A process is a saved set of registers plus an address space. Running several "at once" is
   loading one set, letting it run for 10 ms, saving it and loading the next. */
#include "kernel.h"

enum { STACK_PAGES = 4, KSTACK = 4096, KEYS = 64 };
static struct process {
    struct process_info info;
    struct regs *regs;
    u32 *space;
    u32 until;  /* SLEEPING: the tick to wake at. WAITING_EXIT: the pid to wait for */
} procs[NPROC], *current = procs;  /* slot 0 is the idle loop in kmain: it runs when nothing else can */
static u8 kstacks[NPROC][KSTACK] __attribute__((aligned(16)));
static int next_pid = 1, shell; int running;
static char keys[KEYS]; static u32 keys_in, keys_out;
static char logs[LOGS][LOG_LEN]; static u32 log_count; static int log_at;

/* The kernel's diary: what it refused and whom it stopped. */
static void log_put(char c) { if (log_at < LOG_LEN - 1) logs[log_count % LOGS][log_at++] = c; }
void record(const char *f, ...) {
    memset(logs[log_count % LOGS], 0, LOG_LEN); log_at = 0;
    va_list a; va_start(a, f); format(log_put, f, a); va_end(a);
    log_count++;
}

static struct process *find(int pid) {
    for (struct process *p = procs + 1; p < procs + NPROC; p++) if (p->info.state != FREE && p->info.pid == pid) return p;
    return 0;
}

int spawn(const char *command, int may) {
    char file[NAME] = ""; u32 header[2];     /* "RING" and where to start, put there by programs.ld */
    for (int i = 0; i < NAME - 1 && command[i] && command[i] != ' '; i++) file[i] = command[i];
    int got = file_read(file, 0, header, sizeof header);
    if (got < 0) return got;
    if (got < (int)sizeof header || header[0] != 0x474E4952) return NOT_PROGRAM;  /* or it would run your shopping list */

    struct process *p = procs + 1;
    while (p < procs + NPROC && p->info.state != FREE) p++;
    if (p == procs + NPROC || !(p->space = space_new())) return NO_ROOM;
    u32 *top = 0, size = 0; int ok = 1;
    for (got = PAGE; ok && got == PAGE; size += PAGE) {  /* page by page, until one is not full */
        u32 *page = size < USER_END - USER - (STACK_PAGES + 1) * PAGE ? page_alloc() : 0;
        ok = space_map(p->space, USER + size, page) && (got = file_read(file, size, page, PAGE)) >= 0;
    }
    for (int i = STACK_PAGES; ok && i; i--) { top = page_alloc(); ok = space_map(p->space, USER_END - i * PAGE, top); }
    if (!ok) { space_free(p->space); return NO_ROOM; }

    char *name = (char *)top + PAGE - NAME;  /* the command line goes at the top of the program's stack */
    for (int i = 0; i < NAME - 1 && command[i]; i++) name[i] = command[i];
    ((u32 *)name)[-1] = USER_END - NAME;     /* its first argument */

    p->info = (struct process_info){ next_pid++, READY, may, 0, size / PAGE + STACK_PAGES + 2, "" };
    memcpy(p->info.name, name, NAME);
    /* Pretend the program was interrupted just before its first instruction. "Resuming" it starts it, in ring 3. */
    p->regs = (struct regs *)(kstacks[p - procs] + KSTACK) - 1;
    *p->regs = (struct regs){ .ds = 0x23, .eip = header[1], .cs = 0x1B, .eflags = 0x202, .esp = USER_END - NAME - 8, .ss = 0x23 };
    running++;
    return p->info.pid;
}

static void start_shell(void) { shell = spawn("shell", MAY_SPAWN | MAY_KILL | MAY_OFF | MAY_CHANGE_FILES); }

static void end(struct process *p) {
    asm volatile("mov %0, %%cr3" : : "r"(kernel_space));  /* leave its address space before taking it apart */
    space_free(p->space); p->info.state = FREE; running--;
    for (struct process *q = procs; q < procs + NPROC; q++)
        if (q->info.state == WAITING_EXIT && q->until == (u32)p->info.pid) q->info.state = READY;
}

void fault(struct regs *r) {
    u32 address; asm volatile("mov %%cr2, %0" : "=r"(address));
    const char *why = r->number == 0 ? "it divided by zero" : r->number == 13 ? "it used a privileged instruction" : r->number == 14 ? "it touched memory it does not own" : "it did something illegal";
    print("\033[31mkilled %s (pid %d): %s", current->info.name, current->info.pid, why);
    if (r->number == 14) print(", at 0x%x", address);
    print("\033[0m\n");
    record("killed pid %d: %s", current->info.pid, why);
    end(current);
}

void key(char c) {
    if (c == 3) {  /* Ctrl-C ends whatever the shell is waiting for */
        struct process *s = find(shell), *p = s && s->info.state == WAITING_EXIT ? find(s->until) : 0;
        if (p) { print("^C\n"); end(p); }
        return;
    }
    for (struct process *p = procs; p < procs + NPROC; p++)
        if (p->info.state == WAITING_KEY) { p->regs->eax = c; p->info.state = READY; return; }
    if (keys_in - keys_out < KEYS) keys[keys_in++ % KEYS] = c;  /* typed before anyone asked */
}

void tick(void) {
    current->info.ticks++;
    for (struct process *p = procs; p < procs + NPROC; p++) if (p->info.state == SLEEPING && (int)(ticks - p->until) >= 0) p->info.state = READY;
    /* A full buffer leaves the rest with the sender, or a long paste would lose its end. But while a program runs the
       shell reads nothing, so then the rest is dropped, or Ctrl-C would be stuck behind it. */
    struct process *s = find(shell);
    for (int c; (keys_in - keys_out < KEYS || (s && s->info.state == WAITING_EXIT)) && (c = serial_key()) >= 0;) key(c == '\r' ? '\n' : c == 127 ? '\b' : c);
    if (ticks % (HZ / 2) == 0) status_bar();
}

/* The scheduler: the next one in line that can run. */
struct regs *schedule(struct regs *r, int give_up) {
    if (current->info.state != FREE) current->regs = r;
    if (!find(shell)) start_shell();  /* it crashed or was killed */
    if (give_up || current->info.state != READY || current == procs) {
        struct process *p = current;
        for (int i = 0; i < NPROC; i++) { if (++p == procs + NPROC) p = procs; if (p != procs && p->info.state == READY) break; }
        current = p != procs && p->info.state == READY ? p : procs;
    }
    kernel_stack((u32)kstacks[current - procs] + KSTACK);
    asm volatile("mov %0, %%cr3" : : "r"(current->space));
    return current->regs;
}

static int allowed(int may, const char *what) {
    if (current->info.may & may) return 1;
    record("denied %s to pid %d (%s)", what, current->info.pid, current->info.name);
    return 0;
}
static int mine(u32 address, u32 len) { return space_has(current->space, address, len); }
/* Copies a program's string, checking every byte: it may run off the end of its memory. */
static int text(u32 address, char to[NAME]) {
    memset(to, 0, NAME);
    for (int i = 0; i < NAME - 1; i++) { if (!mine(address + i, 1)) return 0; if (!(to[i] = ((char *)address)[i])) break; }
    return 1;
}

/* Lesson 6: system calls. The program puts a number and up to three arguments in registers and runs "int $0x80".
   Everything here came from a program, so nothing is trusted: pointers are checked, and rights are checked. */
void syscall(struct regs *r) {
    u32 a = r->ebx, b = r->ecx, c = r->edx; int result = -1; char name[NAME];
    switch (r->eax) {
    case SYS_EXIT: end(current); return;
    case SYS_WRITE: if (mine(a, b)) { for (u32 i = 0; i < b; i++) putc(((char *)a)[i]); result = b; } break;
    case SYS_KEY:
        if (keys_in != keys_out) result = keys[keys_out++ % KEYS]; else current->info.state = WAITING_KEY;
        break;
    case SYS_SPAWN:
        if (text(a, name) && allowed(MAY_SPAWN, "spawn")) result = spawn(name, current->info.may & b);  /* never more rights than the parent has */
        break;
    case SYS_WAIT: if (find(a) && find(a) != current) { current->info.state = WAITING_EXIT; current->until = a; } result = 0; break;
    case SYS_KILL: if (allowed(MAY_KILL, "kill") && find(a)) { record("pid %d killed pid %d", current->info.pid, a); result = 0; r->eax = 0; end(find(a)); if (current->info.state == FREE) return; } break;
    case SYS_SLEEP: current->info.state = SLEEPING; current->until = ticks + (a < 1000000 ? a : 1000000) * HZ / 1000 + 1; result = 0; break;
    case SYS_PROCESS: if (a < NPROC && mine(b, sizeof(struct process_info))) { *(struct process_info *)b = procs[a].info; result = 0; } break;
    case SYS_MACHINE: if (mine(a, sizeof(struct machine_info))) { *(struct machine_info *)a = (struct machine_info){ ticks, free_pages, pages, free_blocks, on_disk }; result = 0; } break;
    case SYS_LOG: {  /* a = how many lines back */
        if (a < LOGS && a < log_count && mine(b, LOG_LEN)) { memcpy((char *)b, logs[(log_count - 1 - a) % LOGS], LOG_LEN); result = 0; }
        break; }
    case SYS_OFF: if (allowed(MAY_OFF, "off")) { asm volatile("outw %0, %1" : : "a"((u16)0x2000), "Nd"((u16)0x604)); } break;  /* QEMU's power switch */
    case SYS_FILE: if (mine(b, sizeof(struct file_info))) result = file_info(a, (struct file_info *)b); break;
    case SYS_READ: if (text(a, name) && mine(b, BLOCK)) result = file_read(name, c, (void *)b, BLOCK); break;  /* shortcut: reads by name every time, add open files when that is slow */
    case SYS_STORE: if (text(a, name) && mine(b, c)) result = allowed(MAY_CHANGE_FILES, "write") ? file_write(name, (void *)b, c) : NOT_ALLOWED; break;
    case SYS_REMOVE: if (text(a, name)) result = allowed(MAY_CHANGE_FILES, "delete") ? file_remove(name) : NOT_ALLOWED; break;
    }
    r->eax = result;
}

void process_init(void) { procs[0] = (struct process){ .info = { .state = READY, .name = "idle" }, .space = kernel_space }; }

void kmain(u32 magic, u32 *boot) {
    screen_init();
    print("\033[36mRingOS\033[0m, a small kernel to learn from\n\n");
    if (magic != 0x2BADB002) { print("not started by a multiboot boot loader\n"); for (;;) asm volatile("cli; hlt"); }
    memory_init((1024 + boot[2]) * 1024);  print("\033[32m ok \033[0m paging: %d KB in %d pages\n", pages * 4, pages);
    interrupts_init();                     print("\033[32m ok \033[0m interrupts: clock at %d Hz, keyboard\n", HZ);
    process_init();                        print("\033[32m ok \033[0m processes: room for %d\n", NPROC - 1);
    if (!files_init()) panic("the built-in files are damaged", 0);
    print("\033[32m ok \033[0m files: %s, %d KB free\n", on_disk ? "on disk" : "no RingOS disk found, using a copy in memory", free_blocks / 2);
    start_shell();
    print("\033[32m ok \033[0m shell: pid %d, in ring 3. Type help\n\n", shell);
    for (;;) asm volatile("sti; hlt");  /* the idle loop: sleep until something happens */
}
