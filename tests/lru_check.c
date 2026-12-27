/* Compare lru.h with a naive move-to-front list on random traces. */
#define CAPS 2, 5, 11, 40
#include "lru.h"
#include <stdio.h>
int main(void)
{
    enum { LINES = 97, STEPS = 400000 };
    uint32_t list[LINES], n = 0, seed = 12345;
    uint64_t want[ZONES + 1] = {0}, fresh = 0;
    lru_init(LINES);
    for (int s = 0; s < STEPS; s++) {
        seed = seed * 1103515245u + 12345u;
        uint32_t r = seed >> 16, span = (r & 3) ? 13 : LINES, x = 1 + (seed >> 8) % span, i = 0;
        while (i < n && list[i] != x) i++;
        if (i == n) { fresh++; n++; }
        else { unsigned z = 0; while (z < ZONES && i + 1 > cap[z]) z++; want[z]++; }
        memmove(list + 1, list, i * sizeof(*list));
        list[0] = x;
        lru_touch(x);
        if (memcmp(want, hist, sizeof(want)) || fresh != cold || depth != n) {
            printf("mismatch at %d\n", s); return 1;
        }
    }
    printf("lru.h agrees with the naive list on %d accesses:", STEPS);
    for (unsigned z = 0; z <= ZONES; z++) printf(" %llu", (unsigned long long)hist[z]);
    printf(" cold %llu\n", (unsigned long long)cold);
    return 0;
}
