/* Lesson 2: the screen is memory. Two bytes at 0xB8000 are one character and its colour; write them and it appears.
   Everything is also copied to the serial port, which is how the tests and "make terminal" see it. */
#include "kernel.h"

enum { W = 80, H = 25, COM1 = 0x3F8, GREY = 7 };
static volatile u16 *const vga = (u16 *)0xB8000;
static int row = 1, col, colour = GREY, no_serial;  /* row 0 is the status bar */

static void clear(void) { for (int i = W; i < W * H; i++) vga[i] = ' ' | GREY << 8; row = 1; col = 0; }

void screen_init(void) {
    no_serial = inb(COM1 + 5) == 0xFF;  /* what a port with nothing behind it answers */
    outb(COM1 + 3, 0x80); outb(COM1, 1); outb(COM1 + 1, 0); outb(COM1 + 3, 3); outb(COM1 + 2, 0xC7);  /* 115200 baud, 8 bits */
    clear();
}
int serial_key(void) { return !no_serial && inb(COM1 + 5) & 1 ? inb(COM1) : -1; }

/* The few terminal codes the programs use: ESC[31m colours, ESC[2J clears, ESC[H goes to the top. */
static int escape(char c) {
    static int state; static u32 n;
    if (state == 0) { if (c != 27) return 0; state = 1; n = 0; }
    else if (state == 1) state = c == '[' ? 2 : 0;
    else if (c >= '0' && c <= '9') n = n * 10 + c - '0';
    else {
        static const u8 ansi[8] = {0, 4, 2, 6, 1, 5, 3, 7};
        if (c == 'm') colour = n >= 30 && n <= 37 ? ansi[n - 30] | 8 : GREY;
        if (c == 'J') clear();
        if (c == 'H') { row = 1; col = 0; }
        state = 0;
    }
    return 1;
}

static void serial(char c) { if (no_serial) return; while (!(inb(COM1 + 5) & 0x20)); outb(COM1, c); }

void putc(char c) {
    if (c == '\n') serial('\r');
    serial(c);
    if (escape(c)) return;
    if (c == '\n') { col = 0; row++; }
    else if (c == '\b') { if (col) col--; }
    else if (c == '\r') col = 0;
    else { vga[row * W + col] = (u8)c | colour << 8; if (++col == W) { col = 0; row++; } }
    if (row == H) {  /* scroll: copy every line one up */
        for (int i = W; i < W * (H - 1); i++) vga[i] = vga[i + W];
        for (int i = W * (H - 1); i < W * H; i++) vga[i] = ' ' | GREY << 8;
        row--;
    }
    int at = row * W + col;
    outb(0x3D4, 14); outb(0x3D5, at >> 8); outb(0x3D4, 15); outb(0x3D5, at);  /* move the blinking cursor */
}

void print(const char *f, ...) { va_list a; va_start(a, f); format(putc, f, a); va_end(a); }

static int bar;
static void bar_put(char c) { if (bar < W) vga[bar++] = (u8)c | 0x1F00; }
static void bar_print(const char *f, ...) { va_list a; va_start(a, f); format(bar_put, f, a); va_end(a); }
void status_bar(void) {
    u32 s = ticks / HZ; bar = 0;
    bar_print(" RingOS   up %d:%d%d   programs %d   memory %d of %d KB free", s / 60, s % 60 / 10, s % 10, running, free_pages * 4, pages * 4);
    while (bar < W) bar_put(' ');
}
