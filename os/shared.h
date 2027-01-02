/* What the kernel and the programs both know: the system calls, and a few helpers each side gets its own copy of. */
#pragma once
#include <stdarg.h>
#include <stdint.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;

enum { SYS_EXIT, SYS_WRITE, SYS_KEY, SYS_SPAWN, SYS_WAIT, SYS_KILL, SYS_SLEEP, SYS_PROCESS, SYS_MACHINE, SYS_LOG, SYS_OFF };
enum { MAY_SPAWN = 1, MAY_KILL = 2, MAY_OFF = 4 };
enum { FREE, READY, SLEEPING, WAITING_KEY, WAITING_EXIT };
enum { NPROC = 16, NAME = 64, LOGS = 16, LOG_LEN = 76, HZ = 100 };

struct process_info { int pid, state, may; u32 ticks, pages; char name[NAME]; };
struct machine_info { u32 ticks, free_pages, pages; };

int strlen(const char *s);
int starts(const char *s, const char *with);
int number(const char *s);
void *memcpy(void *to, const void *from, u32 n);
void *memset(void *to, int v, u32 n);
void format(void (*put)(char), const char *f, va_list a);  /* %s %c %d %x %%, with %5d and %-5s padding */
