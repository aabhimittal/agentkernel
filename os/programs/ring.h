/* What every program has: a way to ask the kernel, and a few helpers. */
#include "../shared.h"
static inline int sys(int n, u32 a, u32 b, u32 c) { int r; asm volatile("int $0x80" : "=a"(r) : "a"(n), "b"(a), "c"(b), "d"(c) : "memory"); return r; }
#define A(x) ((u32)(x))
void print(const char *f, ...);
void sleep(int ms);
void work(u32 n);
void main(const char *argument);  /* each program is one of these */
