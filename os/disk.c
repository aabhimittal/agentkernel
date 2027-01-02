/* Lesson 7: the disk. Registers at 0x1F0 take a block number and a command, then hand over 512 bytes, two at a time.
   Without a disk of ours, a copy built into the kernel plays its part, and is gone at power off. */
#include "kernel.h"

enum { ATA = 0x1F0, STATUS = ATA + 7, BUSY = 0x80, FAILED = 0x21, DATA_READY = 8, IDLE = -1, READ = 0x20, WRITE = 0x30, FLUSH = 0xE7 };
extern u8 memory_disk[];
static int real;

/* shortcut: the whole machine waits for the disk, use its interrupt when programs should run meanwhile */
static int wait(int want) {  /* IDLE: whatever the last command left behind, its error flag stays up until the next one */
    for (int i = 0; i < 4; i++) inb(0x3F6);  /* the disk needs a moment before its status is true */
    for (u32 i = 0; i < 10000000; i++) {
        u8 s = inb(STATUS);
        if (s & BUSY) continue;
        if (want == IDLE) return 1;
        if (s & FAILED) return 0;
        if ((s & want) == want) return 1;
    }
    return 0;
}
static int ata(int command, u32 block, void *data) {
    outb(ATA + 6, 0xE0);  /* the first disk */
    u8 s = inb(0x3F6);
    if (s == 0 || s == 0xFF || !wait(IDLE)) return 0;  /* nobody there */
    outb(ATA + 2, 1); outb(ATA + 3, block); outb(ATA + 4, block >> 8); outb(ATA + 5, block >> 16);
    outb(STATUS, command);
    if (command == FLUSH) return wait(0);
    if (!wait(DATA_READY)) return 0;
    u32 words = BLOCK / 2;
    if (command == READ) { asm volatile("rep insw" : "+D"(data), "+c"(words) : "d"(ATA) : "memory"); return 1; }
    asm volatile("rep outsw" : "+S"(data), "+c"(words) : "d"(ATA) : "memory");
    return wait(0);
}

void disk_use(int real_one) { real = real_one; outb(0x3F6, 2); }  /* 2: no interrupts, we ask instead */
int disk_read(u32 block, void *to) { if (real) return ata(READ, block, to); memcpy(to, memory_disk + block * BLOCK, BLOCK); return 1; }
int disk_write(u32 block, const void *from) { if (real) return ata(WRITE, block, (void *)from); memcpy(memory_disk + block * BLOCK, from, BLOCK); return 1; }
/* A disk may keep writes in its own memory and do them in any order. This waits until all of them are safe. */
int disk_flush(void) { return !real || ata(FLUSH, 0, 0); }
