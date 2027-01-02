#pragma once
#include "shared.h"

/* What a program was doing, as pushed by the CPU and by boot.S when an interrupt stopped it. Lowest address first. */
struct regs { u32 ds, edi, esi, ebp, unused, ebx, edx, ecx, eax, number, error, eip, cs, eflags, esp, ss; };

enum { PAGE = 4096, USER = 0x40000000, USER_END = USER + 0x400000, KERNEL_END = 64 << 20 };

static inline void outb(u16 port, u8 v) { asm volatile("outb %0, %1" : : "a"(v), "Nd"(port)); }
static inline u8 inb(u16 port) { u8 v; asm volatile("inb %1, %0" : "=a"(v) : "Nd"(port)); return v; }

/* screen.c */
void screen_init(void);
void putc(char c);
void print(const char *f, ...);
void status_bar(void);
int serial_key(void);
/* memory.c */
extern u32 free_pages, pages, kernel_space[1024];
void memory_init(u32 top);
u32 *page_alloc(void);
void page_free(u32 *page);
u32 *space_new(void);
int space_map(u32 *space, u32 address, u32 *page);
void space_free(u32 *space);
int space_has(u32 *space, u32 address, u32 len);
/* interrupts.c */
extern u32 ticks;
void interrupts_init(void);
void kernel_stack(u32 top);
void panic(const char *why, struct regs *r);
/* disk.c */
void disk_use(int real);
int disk_read(u32 block, void *to);
int disk_write(u32 block, const void *from);
int disk_flush(void);
/* files.c: 0 or a count, or one of the negative codes in shared.h */
extern u32 free_blocks;
extern int on_disk;
int files_init(void);
int file_info(u32 i, struct file_info *to);
int file_read(const char *name, u32 at, void *to, u32 len);
int file_write(const char *name, const void *data, u32 len);
int file_remove(const char *name);
/* process.c */
extern int running;
void process_init(void);
void record(const char *f, ...);
int spawn(const char *command, int may);
void key(char c);
void tick(void);
void fault(struct regs *r);
void syscall(struct regs *r);
struct regs *schedule(struct regs *r, int give_up);
