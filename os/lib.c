/* There is no C library down here, so even strlen has to be written. */
#include "shared.h"

int strlen(const char *s) { int n = 0; while (s[n]) n++; return n; }
int starts(const char *s, const char *with) { while (*with) if (*s++ != *with++) return 0; return 1; }
int same(const char *a, const char *b) { while (*a && *a == *b) { a++; b++; } return *a == *b; }
int number(const char *s) { int n = 0; while (*s >= '0' && *s <= '9' && n < 100000000) n = n * 10 + *s++ - '0'; return n; }
/* volatile stops the compiler from turning these loops into calls to themselves */
void *memcpy(void *to, const void *from, u32 n) { volatile u8 *t = to; const u8 *f = from; while (n--) *t++ = *f++; return to; }
void *memset(void *to, int v, u32 n) { volatile u8 *t = to; while (n--) *t++ = v; return to; }

void format(void (*put)(char), const char *f, va_list a) {
    for (; *f; f++) {
        if (*f != '%' || *++f == '%') { put(*f); continue; }
        int left = *f == '-', width = 0;
        if (left) f++;
        while (*f >= '0' && *f <= '9') width = width * 10 + *f++ - '0';
        char buf[12], *s = buf + 11; *s = 0;
        if (*f == 's') s = va_arg(a, char *);
        else if (*f == 'c') *--s = va_arg(a, int);
        else {
            u32 base = *f == 'x' ? 16 : 10, v = va_arg(a, u32); int minus = base == 10 && (int)v < 0;
            if (minus) v = -v;
            do *--s = "0123456789abcdef"[v % base]; while (v /= base);
            if (minus) *--s = '-';
        }
        int pad = width - strlen(s);
        while (!left && pad-- > 0) put(' ');
        while (*s) put(*s++);
        while (left && pad-- > 0) put(' ');
    }
}
