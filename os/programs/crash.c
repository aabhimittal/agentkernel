/* Every way to go wrong. Only this program should suffer. */
#include "ring.h"

static int fall(int n) { volatile char hole[512]; hole[0] = n; return n ? fall(n + 1) + hole[0] : 0; }
void main(const char *how) {
    if (starts(how, "kernel")) *(volatile int *)0x100000 = 0;              /* overwrite the kernel */
    if (starts(how, "null")) *(volatile int *)0 = 0;
    if (starts(how, "cpu")) asm volatile("cli");                           /* switch off interrupts, to keep the CPU forever */
    if (starts(how, "port")) asm volatile("outb %0, $0x64" : : "a"((u8)0xFE));  /* reset the machine */
    if (starts(how, "zero")) asm volatile("xor %%ecx, %%ecx; div %%ecx" : : : "eax", "ecx", "edx");  /* in C the compiler would remove it */
    if (starts(how, "stack")) fall(1);
    if (starts(how, "syscall")) {                                          /* trick the kernel into doing it for us */
        u32 kernel = 0x100000, edge = 0x403FFFF8;  /* edge: the last 8 bytes of our memory */
        int no = 0;
        no += sys(SYS_WRITE, kernel, 16, 0) < 0;      no += sys(SYS_MACHINE, kernel, 0, 0) < 0;       no += sys(SYS_WRITE, edge, 0xFFFFFFF0, 0) < 0;
        no += sys(SYS_PROCESS, 1, edge, 0) < 0;       no += sys(SYS_SPAWN, kernel, 0, 0) < 0;         no += sys(SYS_FILE, 0, edge, 0) < 0;
        no += sys(SYS_READ, A("notes"), kernel, 0) < 0;  no += sys(SYS_READ, A("notes"), edge, 0) < 0;  no += sys(SYS_REMOVE, kernel, 0, 0) < 0;
        print("the kernel refused %d of 9 bad pointers\n", no);
    }
    else print("usage: crash kernel|null|cpu|port|zero|stack|syscall\n");
}
