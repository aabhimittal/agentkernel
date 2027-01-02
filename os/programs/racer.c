/* One runner of race. */
#include "ring.h"

void main(const char *letter) { for (int i = 0; i < 10; i++) { work(4000000); print("\033[%dm%c\033[0m", 31 + *letter % 3, *letter); } }
