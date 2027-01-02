#include "ring.h"

void main(const char *to) { for (int i = 1, n = *to ? number(to) : 3; i <= n; i++) { print("%d\n", i); sleep(1000); } }
