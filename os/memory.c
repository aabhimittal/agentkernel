/* Lesson 3: memory. Two separate ideas.
   1. The page allocator: RAM is cut into 4 KB pages. Free ones form a chain, each holding the address of the next.
   2. Address spaces: every program believes it owns address 0x40000000. The CPU looks each address up in the running
      program's own table, so the same address leads to different RAM, and an address not in the table leads nowhere. */
#include "kernel.h"

enum { PRESENT = 1, WRITE = 2, FOR_USER = 4, HUGE = 0x80 };
extern char kernel_end[];
u32 free_pages, pages, kernel_space[1024] __attribute__((aligned(PAGE)));
static u32 *chain;

void page_free(u32 *page) { *page = (u32)chain; chain = page; free_pages++; }
u32 *page_alloc(void) {
    u32 *page = chain;
    if (!page) return 0;
    chain = (u32 *)*page; free_pages--;
    return memset(page, 0, PAGE);  /* or a program could read what the last one left behind */
}

void memory_init(u32 top) {
    if (top > KERNEL_END) top = KERNEL_END;  /* shortcut: uses at most 64 MB, map more when programs need it */
    for (u32 p = ((u32)kernel_end + PAGE - 1) & -PAGE; p + PAGE <= top; p += PAGE) page_free((u32 *)p);
    pages = free_pages;
    /* The kernel sees RAM at its real addresses, through 4 MB pages. Without FOR_USER, programs cannot touch them. */
    for (u32 i = 0; i < KERNEL_END >> 22; i++) kernel_space[i] = i << 22 | HUGE | WRITE | PRESENT;
    asm volatile("mov %%cr4, %%eax; or $0x10, %%eax; mov %%eax, %%cr4; mov %0, %%cr3; mov %%cr0, %%eax; or $0x80010000, %%eax; mov %%eax, %%cr0"
                 : : "r"(kernel_space) : "eax", "memory");
}

/* A space is a page of 1024 entries, each leading to a table of 1024 pages. Ours use one table: 4 MB at USER. */
static u32 *table(u32 *space) { return (u32 *)(space[USER >> 22] & -PAGE); }

u32 *space_new(void) {
    u32 *space = page_alloc(), *t = page_alloc();
    if (!space || !t) { if (space) page_free(space); if (t) page_free(t); return 0; }
    memcpy(space, kernel_space, (KERNEL_END >> 22) * 4);  /* the kernel is in every space, so interrupts work anywhere */
    space[USER >> 22] = (u32)t | FOR_USER | WRITE | PRESENT;
    return space;
}
int space_map(u32 *space, u32 address, u32 *page) {
    if (!page) return 0;
    table(space)[address >> 12 & 1023] = (u32)page | FOR_USER | WRITE | PRESENT;  /* shortcut: code is writable too, split it when programs are loaded from files */
    return 1;
}
void space_free(u32 *space) {
    u32 *t = table(space);
    for (int i = 0; i < 1024; i++) if (t[i] & PRESENT) page_free((u32 *)(t[i] & -PAGE));
    page_free(t); page_free(space);
}
/* May this program use these bytes? Asked before the kernel follows any pointer a program gives it. */
int space_has(u32 *space, u32 address, u32 len) {
    if (address < USER || address >= USER_END || len > USER_END - address) return 0;
    for (u32 a = address & -PAGE; a < address + len; a += PAGE) if (!(table(space)[a >> 12 & 1023] & PRESENT)) return 0;
    return 1;
}
