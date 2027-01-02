/* Lesson 8: files. To the disk there are only numbered blocks. A file is a name in the directory that leads to its first
   block, and a table that says which block comes after each one, like a treasure hunt.
   A change first writes everything to unused blocks. The last step, one block of the directory, switches the name to
   them. So a power cut leaves the old file or the new one, never a mix. mkfs.py describes the layout. */
#include "kernel.h"

enum { BLOCKS = 512, TABLE = 1, DIR = 3, DATA = 7, FILES = 64, PER_BLOCK = BLOCK / 32 };
static struct entry { char name[FILE_NAME]; u32 size; u16 first, locked; u32 unused; } dir[FILES];
static u16 next[BLOCKS]; static u8 used[BLOCKS], buffer[BLOCK];
u32 free_blocks; int on_disk;

static u32 blocks_of(u32 size) { return (size + BLOCK - 1) / BLOCK; }
static int valid(const char *name) {
    int n = strlen(name);
    for (int i = 0; i < n; i++) if (name[i] <= ' ' || name[i] > '~') return 0;
    return n && n < FILE_NAME;
}
static struct entry *find(const char *name) {
    for (struct entry *e = dir; e < dir + FILES; e++) if (e->name[0] && same(e->name, name)) return e;
    return 0;
}
static void mark(struct entry *e, int value) {
    u32 b = e->first;
    for (u32 n = blocks_of(e->size); n--; b = next[b]) { used[b] = value; free_blocks += value ? -1 : 1; }
}

/* Believes nothing it reads: a block number that is off, or used twice, would have us write over other files. */
static int mount(void) {
    static const char label[8] = "RingFS1"; u32 blocks;
    memset(used, 0, sizeof used); free_blocks = BLOCKS - DATA;
    if (!disk_read(0, buffer)) return 0;
    memcpy(&blocks, buffer + 8, 4);
    if (buffer[7] || !same((char *)buffer, label) || blocks != BLOCKS) return 0;
    for (u32 i = 0; i < sizeof next / BLOCK; i++) if (!disk_read(TABLE + i, (u8 *)next + i * BLOCK)) return 0;
    for (u32 i = 0; i < sizeof dir / BLOCK; i++) if (!disk_read(DIR + i, (u8 *)dir + i * BLOCK)) return 0;
    if (!disk_read(BLOCKS - 1, buffer)) return 0;  /* all of it is there */
    for (struct entry *e = dir; e < dir + FILES; e++) {
        if (!e->name[0]) continue;
        if (e->name[FILE_NAME - 1] || !valid(e->name) || e->size > BLOCKS * BLOCK) return 0;
        u32 b = e->first;
        for (u32 n = blocks_of(e->size); n--; b = next[b]) { if (b < DATA || b >= BLOCKS || used[b]) return 0; used[b] = 1; free_blocks--; }
    }
    return find("shell") != 0;
}
int files_init(void) {
    disk_use(1); on_disk = mount();
    if (!on_disk) { disk_use(0); if (!mount()) return 0; }  /* not ours, so never write to it: it may be somebody's Windows */
    return 1;
}

int file_info(u32 i, struct file_info *to) {
    if (i >= FILES) return NO_FILE;
    memcpy(to->name, dir[i].name, FILE_NAME); to->size = dir[i].size; to->locked = dir[i].locked;
    return 0;
}
int file_read(const char *name, u32 at, void *to, u32 len) {
    struct entry *e = find(name);
    if (!e) return NO_FILE;
    if (at >= e->size) return 0;
    if (len > e->size - at) len = e->size - at;
    u32 b = e->first, done = 0;
    for (u32 skip = at / BLOCK; skip--;) b = next[b];
    for (; done < len; b = next[b]) {
        u32 from = (at + done) % BLOCK, n = BLOCK - from < len - done ? BLOCK - from : len - done;
        if (!disk_read(b, buffer)) return DISK_FAILED;
        memcpy((u8 *)to + done, buffer + from, n); done += n;
    }
    return len;
}

/* The one step that makes a change real. If it fails, we cannot know which version the disk kept. Reusing the blocks of
   either could mix two files, so nothing is changed any more until a restart reads the disk again. */
static int failed;
static int commit(struct entry *e, struct entry now) {
    struct entry before = *e; u32 i = (e - dir) / PER_BLOCK;
    *e = now;
    if (disk_flush() && disk_write(DIR + i, dir + i * PER_BLOCK) && disk_flush()) return 0;
    *e = before; failed = 1;
    return DISK_FAILED;
}
int file_write(const char *name, const void *data, u32 len) {
    struct entry *e = find(name), now = { .size = len }; u32 need = blocks_of(len), at = DATA, last = 0;
    if (!valid(name)) return BAD_NAME;
    if (e && e->locked) return LOCKED;
    if (failed) return DISK_FAILED;
    if (!e) { for (e = dir; e < dir + FILES && e->name[0]; e++); if (e == dir + FILES) return FULL; }
    if (len > BLOCKS * BLOCK || need > free_blocks) return FULL;
    memcpy(now.name, name, strlen(name));
    for (u32 i = 0; i < need; i++, last = at++) {  /* the blocks are not marked used yet, so giving up halfway costs nothing */
        while (used[at]) at++;
        u32 n = len - i * BLOCK < BLOCK ? len - i * BLOCK : BLOCK;
        memset(buffer, 0, BLOCK); memcpy(buffer, (const u8 *)data + i * BLOCK, n);
        if (!disk_write(at, buffer)) return DISK_FAILED;
        if (i) next[last] = at; else now.first = at;
    }
    for (u32 i = 0; i < sizeof next / BLOCK; i++) if (!disk_write(TABLE + i, (u8 *)next + i * BLOCK)) return DISK_FAILED;
    struct entry before = *e;
    if (commit(e, now)) return DISK_FAILED;
    if (before.name[0]) mark(&before, 0);
    mark(e, 1);
    return 0;
}
int file_remove(const char *name) {
    struct entry *e = find(name);
    if (!e) return NO_FILE;
    if (e->locked) return LOCKED;
    if (failed) return DISK_FAILED;
    struct entry before = *e;
    if (commit(e, (struct entry){0})) return DISK_FAILED;
    mark(&before, 0);
    return 0;
}
