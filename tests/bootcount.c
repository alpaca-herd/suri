/* QEMU TCG plugin. Build-side measurement only: how much work is booting the real guest?
 *
 * Instructions are counted inline, one by one, on the single vCPU. Data accesses to RAM
 * feed an LRU stack (lru.h) and a bitmap of distinct 8-byte words written. A row with all
 * counters is written for every byte sent to the virt UART, and for the first execution
 * of each address given as at=NAME:HEX. Page table walks are not visible to plugins.
 * With map=System.map, kernel instructions are also counted per function. That profile is
 * written once, when the text given as until=TEXT first appears on the UART.
 * With vga=1 the machine is a PC: RAM starts at 0, instructions from 0xC0000 up are BIOS,
 * and rows are written for character cells of the VGA text screen instead. */
#include <glib.h>
#include <inttypes.h>
#include <stdio.h>
#include <qemu-plugin.h>
#include "lru.h"

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;
static uint64_t RAM = 0x80000000ull;
static gboolean vga;
#define KERNEL_LOAD 0x80200000ull
#define UART 0x10000000ull

enum { FIRMWARE, EARLY, KERNEL, USER, CLASSES };
typedef struct { uint64_t n[CLASSES]; } Insns;
typedef struct { char *name; uint64_t pc; gboolean hit; } Stop;
static qemu_plugin_u64 count[CLASSES];
static uint64_t loads, stores, words, limit;
static uint8_t *written;
static Stop stops[16];
static unsigned nstops;
static gboolean user_seen;
static GArray *starts;      /* function addresses, ascending */
static GPtrArray *names;
static struct qemu_plugin_scoreboard *profile;
static const char *until;
static size_t matched;
static FILE *out;

static void row(unsigned cpu, const char *tag, const char *name, unsigned value)
{
    fprintf(out, "%s %s %u", tag, name, value);
    for (int i = 0; i < CLASSES; i++) fprintf(out, " %" PRIu64, qemu_plugin_u64_get(count[i], cpu));
    fprintf(out, " %" PRIu64 " %" PRIu64 " %" PRIu64 " %u %" PRIu64, loads, stores, words, depth, cold);
    for (unsigned z = 0; z <= ZONES; z++) fprintf(out, " %" PRIu64, hist[z]);
    fputc('\n', out);
}

static void read_map(const char *path)
{
    char *text = NULL;
    starts = g_array_new(FALSE, FALSE, sizeof(uint64_t));
    names = g_ptr_array_new();
    if (!g_file_get_contents(path, &text, NULL, NULL)) return;
    for (char *line = strtok(text, "\n"); line; line = strtok(NULL, "\n")) {
        uint64_t at;
        char kind, name[256];
        if (sscanf(line, "%" SCNx64 " %c %255s", &at, &kind, name) != 3 || !strchr("tTwW", kind)) continue;
        if (starts->len && at < g_array_index(starts, uint64_t, starts->len - 1)) continue;
        g_array_append_val(starts, at);
        g_ptr_array_add(names, g_strdup(name));
    }
    g_free(text);
    if (starts->len) profile = qemu_plugin_scoreboard_new(starts->len * sizeof(uint64_t));
}

static qemu_plugin_u64 slot(unsigned i) { return (qemu_plugin_u64) {profile, i * sizeof(uint64_t)}; }

static int function_at(uint64_t pc)
{
    unsigned lo = 0, hi = starts->len;
    while (lo < hi) {
        unsigned mid = (lo + hi) / 2;
        if (g_array_index(starts, uint64_t, mid) <= pc) lo = mid + 1;
        else hi = mid;
    }
    return (int)lo - 1;
}

static void console(unsigned cpu, unsigned char c)
{
    if (!until || !profile || !until[matched]) return;
    matched = c == (unsigned char)until[matched] ? matched + 1 : c == (unsigned char)until[0];
    if (until[matched]) return;
    for (unsigned i = 0; i < starts->len; i++) {
        uint64_t n = qemu_plugin_u64_get(slot(i), cpu);
        if (n) fprintf(out, "F %s %" PRIu64 "\n", (char *)g_ptr_array_index(names, i), n);
    }
}

static void reached(unsigned cpu, void *data)
{
    Stop *s = data;
    if (!s->hit) { s->hit = TRUE; row(cpu, "A", s->name, 0); }
}

static void mem(unsigned cpu, qemu_plugin_meminfo_t info, uint64_t va, void *data)
{
    (void)data;
    gboolean store = qemu_plugin_mem_is_store(info);
    struct qemu_plugin_hwaddr *hw = qemu_plugin_get_hwaddr(info, va);
    if (store) stores++; else loads++;
    if (!hw) return;
    uint64_t pa = qemu_plugin_hwaddr_phys_addr(hw);
    if (vga && pa >= 0xb8000 && pa < 0xc0000) {
        if (!store) return;
        qemu_plugin_mem_value v = qemu_plugin_mem_get_value(info);
        char at[16];
        g_snprintf(at, sizeof(at), "%u", (unsigned)(pa - 0xb8000));
        row(cpu, "V", at, v.type == QEMU_PLUGIN_MEM_VALUE_U8 ? v.data.u8 :
                          v.type == QEMU_PLUGIN_MEM_VALUE_U16 ? 0x10000 | v.data.u16 : 0);
        fflush(out);
        return;
    }
    if (qemu_plugin_hwaddr_is_io(hw)) {
        if (store && pa == UART) {
            uint8_t c = qemu_plugin_mem_get_value(info).data.u8;
            row(cpu, "C", "-", c);
            console(cpu, c);
        }
        return;
    }
    if (pa < RAM || pa >= RAM + limit) return;
    lru_touch(((pa - RAM) >> 6) + 1);
    if (store) {
        uint64_t w = (pa - RAM) >> 3;
        if (!(written[w >> 3] >> (w & 7) & 1)) { written[w >> 3] |= 1 << (w & 7); words++; }
    }
}

static int class_of(uint64_t pc)
{
    if (vga) return pc >= 0xc0000 ? FIRMWARE : EARLY;
    if (pc >> 63) return KERNEL;
    if (pc < 0x10000 || (pc >= RAM && pc < KERNEL_LOAD)) return FIRMWARE;
    return pc >= KERNEL_LOAD && pc < RAM + limit ? EARLY : USER;
}

static void translate(struct qemu_plugin_tb *tb, void *data)
{
    (void)data;
    for (size_t i = 0; i < qemu_plugin_tb_n_insns(tb); i++) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        uint64_t pc = qemu_plugin_insn_vaddr(insn);
        int c = class_of(pc);
        qemu_plugin_register_vcpu_insn_exec_inline_per_vcpu(insn, QEMU_PLUGIN_INLINE_ADD_U64, count[c], 1);
        qemu_plugin_register_vcpu_mem_cb(insn, mem, QEMU_PLUGIN_CB_NO_REGS, QEMU_PLUGIN_MEM_RW, NULL);
        int f = c == KERNEL && profile ? function_at(pc) : -1;
        if (f >= 0)
            qemu_plugin_register_vcpu_insn_exec_inline_per_vcpu(insn, QEMU_PLUGIN_INLINE_ADD_U64, slot(f), 1);
        if (c == USER && !user_seen) {
            user_seen = TRUE;
            stops[nstops].name = g_strdup("first_user");
            stops[nstops++].pc = pc;
        }
        for (unsigned s = 0; s < nstops; s++)
            if (stops[s].pc == pc && !stops[s].hit)
                qemu_plugin_register_vcpu_insn_exec_cb(insn, reached, QEMU_PLUGIN_CB_NO_REGS, &stops[s]);
    }
}

static void finish(void *data) { (void)data; row(0, "E", "exit", 0); fclose(out); }

QEMU_PLUGIN_EXPORT int qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info,
                                           int argc, char **argv)
{
    const char *path = NULL;
    for (int i = 0; i < argc; i++) {
        if (g_str_has_prefix(argv[i], "out=")) path = argv[i] + 4;
        else if (g_str_has_prefix(argv[i], "mb=")) limit = g_ascii_strtoull(argv[i] + 3, NULL, 10) << 20;
        else if (g_str_has_prefix(argv[i], "vga=")) { vga = TRUE; RAM = 0; }
        else if (g_str_has_prefix(argv[i], "map=")) read_map(argv[i] + 4);
        else if (g_str_has_prefix(argv[i], "until=")) until = g_strdup(argv[i] + 6);
        else if (g_str_has_prefix(argv[i], "at=") && nstops < 12) {
            char **kv = g_strsplit(argv[i] + 3, ":", 2);
            stops[nstops].name = kv[0];
            stops[nstops++].pc = g_ascii_strtoull(kv[1], NULL, 16);
        }
    }
    if (!path || !limit || info->system.smp_vcpus != 1 || !(out = fopen(path, "w"))) return -1;
    written = calloc(limit >> 6, 1);
    lru_init(limit >> 6);
    struct qemu_plugin_scoreboard *board = qemu_plugin_scoreboard_new(sizeof(Insns));
    for (int i = 0; i < CLASSES; i++) {
        count[i] = qemu_plugin_scoreboard_u64_in_struct(board, Insns, n);
        count[i].offset += i * sizeof(uint64_t);
    }
    qemu_plugin_register_vcpu_tb_trans_cb(id, translate, NULL);
    qemu_plugin_register_atexit_cb(id, finish, NULL);
    return 0;
}
