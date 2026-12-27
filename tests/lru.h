/* Exact LRU stack over 64-byte lines. One trace yields the miss counts of fully
 * associative caches of every listed capacity at once: hist[z] counts accesses whose
 * reuse distance lies in (cap[z-1], cap[z]] lines, hist[ZONES] those beyond the last. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifndef CAPS
#define CAPS 8, 64, 512, 4096, 32768, 262144
#endif
static const uint32_t cap[] = {CAPS};
#define ZONES (sizeof(cap) / sizeof(cap[0]))
#define ABSENT 255

static uint32_t *before, *after, head, tail, depth, mark[ZONES];
static uint8_t *zone;
static uint64_t hist[ZONES + 1], cold;

static void lru_init(uint32_t lines)
{
    before = calloc(lines + 1, sizeof(*before));
    after = calloc(lines + 1, sizeof(*after));
    zone = malloc(lines + 1);
    memset(zone, ABSENT, lines + 1);
}

/* x is a line index + 1. Zero means "no line". */
static void lru_touch(uint32_t x)
{
    unsigned z = zone[x], limit = z == ABSENT ? ZONES : z;
    if (x == head) { hist[0]++; return; }
    for (unsigned i = 0; i < limit; i++)
        if (mark[i]) { zone[mark[i]] = i + 1; mark[i] = before[mark[i]]; }
    if (z == ABSENT) {
        cold++;
        depth++;
        if (!tail) tail = x;
    } else {
        hist[z]++;
        if (z < ZONES && mark[z] == x) mark[z] = before[x];
        after[before[x]] = after[x];
        if (after[x]) before[after[x]] = before[x];
        else tail = before[x];
    }
    before[x] = 0;
    after[x] = head;
    if (head) before[head] = x;
    head = x;
    zone[x] = 0;
    if (z == ABSENT)
        for (unsigned i = 0; i < ZONES; i++)
            if (depth == cap[i]) mark[i] = tail;
}
