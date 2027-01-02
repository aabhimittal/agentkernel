/* Lesson 4: interrupts. The CPU keeps a table of 256 addresses to jump to when something needs attention. It is the
   only way into the kernel, and programs may only use number 0x80 on purpose. */
#include "kernel.h"

enum { TIMER = 32, KEYBOARD = 33, SYSCALL = 0x80 };
extern u32 vectors[256];
void load_tables(void *gdt, void *idt);
u32 ticks;

static struct { u32 link, esp0, ss0, rest[23]; } tss = { .ss0 = 0x10 };  /* which stack to use when a program is interrupted */
static u32 gdt[12] = {  /* who may do what. Ring 0 may do anything; ring 3 may not touch the hardware */
    0, 0,  0x0000FFFF, 0x00CF9A00 /* kernel code */,  0x0000FFFF, 0x00CF9200 /* kernel data */,
    0x0000FFFF, 0x00CFFA00 /* program code */,  0x0000FFFF, 0x00CFF200 /* program data */ };
static struct { u16 low, segment, flags, high; } idt[256];
struct pointer { u16 size; u32 address; } __attribute__((packed));

void kernel_stack(u32 top) { tss.esp0 = top; }

void interrupts_init(void) {
    u32 t = (u32)&tss; tss.rest[22] = sizeof tss << 16;  /* no table of allowed hardware ports: programs get none */
    gdt[10] = t << 16 | (sizeof tss - 1); gdt[11] = (t & 0xFF000000) | 0x8900 | (t >> 16 & 0xFF);
    for (int i = 0; i < 256; i++) {
        idt[i].low = vectors[i]; idt[i].high = vectors[i] >> 16; idt[i].segment = 0x08;
        idt[i].flags = i == SYSCALL ? 0xEE00 : 0x8E00;
    }
    struct pointer g = { sizeof gdt - 1, (u32)gdt }, d = { sizeof idt - 1, (u32)idt };
    load_tables(&g, &d);
    /* hardware interrupts arrive as 0-15, which clash with the CPU's own errors. Move them to 32-47 */
    outb(0x20, 0x11); outb(0xA0, 0x11); outb(0x21, 32); outb(0xA1, 40); outb(0x21, 4); outb(0xA1, 2); outb(0x21, 1); outb(0xA1, 1);
    outb(0x21, 0xFC); outb(0xA1, 0xFF);  /* only the clock and the keyboard */
    u32 every = 1193182 / HZ; outb(0x43, 0x36); outb(0x40, every); outb(0x40, every >> 8);
}

static void keyboard(void) {
    static const char plain[] = "\0\0331234567890-=\b\tqwertyuiop[]\n\0asdfghjkl;'`\0\\zxcvbnm,./\0*\0 ";
    static const char shifted[] = "\0\033!@#$%^&*()_+\b\tQWERTYUIOP{}\n\0ASDFGHJKL:\"~\0|ZXCVBNM<>?\0*\0 ";
    static int shift, ctrl;
    u8 code = inb(0x60), down = !(code & 0x80); code &= 0x7F;
    if (code == 42 || code == 54) shift = down;
    else if (code == 29) ctrl = down;
    else if (down && code < sizeof plain - 1) {
        char c = (shift ? shifted : plain)[code];
        if (ctrl && plain[code] >= 'a') c = plain[code] - 'a' + 1;
        if (c) key(c);
    }
}

void panic(const char *why, struct regs *r) {
    print("\033[31m\nKERNEL PANIC: %s\n", why);
    if (r) print("interrupt %d, error %x, at %x\n", r->number, r->error, r->eip);
    for (;;) asm volatile("cli; hlt");
}

/* Called from boot.S with the interrupted program's registers. Returns the registers to continue with. */
struct regs *interrupt(struct regs *r) {
    int give_up = 0;
    if (r->number >= 32 && r->number < 48) {
        if (r->number >= 40) outb(0xA0, 0x20);
        outb(0x20, 0x20);  /* "got it", or the next one never comes */
    }
    if (r->number == TIMER) { ticks++; tick(); give_up = 1; }
    else if (r->number == KEYBOARD) keyboard();
    else if (r->number == SYSCALL) syscall(r);
    else if (r->number < 32) { if (r->cs == 0x08) panic("the kernel itself failed", r); fault(r); }
    return schedule(r, give_up);
}
