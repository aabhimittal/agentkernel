/* What the kernel and the programs both know: the system calls, and a few helpers each side gets its own copy of. */
#pragma once
#include <stdarg.h>
#include <stdint.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32;

enum { SYS_EXIT, SYS_WRITE, SYS_KEY, SYS_SPAWN, SYS_WAIT, SYS_KILL, SYS_SLEEP, SYS_PROCESS, SYS_MACHINE, SYS_LOG, SYS_OFF,
       SYS_FILE, SYS_READ, SYS_STORE, SYS_REMOVE };
enum { MAY_SPAWN = 1, MAY_KILL = 2, MAY_OFF = 4, MAY_CHANGE_FILES = 8 };
enum { NO_ROOM = -1, NO_FILE = -2, NOT_PROGRAM = -3, BAD_NAME = -4, LOCKED = -5, FULL = -6, DISK_FAILED = -7, NOT_ALLOWED = -8 };
enum { FREE, READY, SLEEPING, WAITING_KEY, WAITING_EXIT };
enum { NPROC = 16, NAME = 64, LOGS = 16, LOG_LEN = 76, HZ = 100, BLOCK = 512, FILE_NAME = 20 };

struct process_info { int pid, state, may; u32 ticks, pages; char name[NAME]; };
struct machine_info { u32 ticks, free_pages, pages, free_blocks, on_disk; };
struct file_info { char name[FILE_NAME]; u32 size, locked; };

int strlen(const char *s);
int starts(const char *s, const char *with);
int same(const char *a, const char *b);
int number(const char *s);
void *memcpy(void *to, const void *from, u32 n);
void *memset(void *to, int v, u32 n);
void format(void (*put)(char), const char *f, va_list a);  /* %s %c %d %x %%, with %5d and %-5s padding */
