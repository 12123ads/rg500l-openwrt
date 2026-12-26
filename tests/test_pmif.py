"""Exercise the same MT6330 request encoder and calendar reader as the lab driver."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK


class Snapshot(unittest.TestCase):
    def test_fsm_and_timeout_latch(self):
        src = (HERE / "pmif/rg500l-pmif.c").read_text()
        constants = src[src.index("#define RG_ACCESS"):src.index("struct rg_bus {")]
        read = src[src.index("static int rg_bus_read_request("):src.index("static int rg_fetch(")] + "#endif\n"
        code = r"""
#include <assert.h>
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include "snapshot.h"
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define IS_ENABLED(option) 1
#define SPMI_CMD_EXT_READ 0x20
#define SPMI_CMD_EXT_READL 0x38
struct rg_bus { uintptr_t base; unsigned lock; bool failed; };
struct spmi_controller { struct rg_bus bus; };
#define spmi_controller_get_drvdata(c) (&(c)->bus)
#define mutex_lock(p) assert(++*(p) == 1)
#define mutex_unlock(p) assert(--*(p) == 0)
static int rg_ready(struct rg_bus *b) { return b->failed ? -EIO : 0; }
static unsigned int phase, fault, commands, clears;
""" + constants + r"""
static u32 readl(uintptr_t addr) {
    if (addr == RG_STATUS) return phase;
    assert(addr == RG_RDATA && phase == RG_VALID);
    return 0x12345678;
}
static void writel(u32 v, uintptr_t addr) {
    if (addr == RG_ACCESS) {
        assert(phase == 0 && v == 0xc4010592U);
        commands++;
        phase = fault == 1 ? 2 : RG_VALID;
    } else {
        assert(addr == RG_CLEAR && phase == RG_VALID && v == 1);
        clears++;
        if (fault != 2) phase = 0;
    }
}
#define readl_poll_timeout(addr, val, condition, delay, limit) \
    ((val) = readl(addr), (condition) ? 0 : -ETIMEDOUT)
""" + read + r"""
int main(void) {
    struct spmi_controller c = {0};
    u8 out[2] = {0};
    assert(rg_read(&c,0x38,4,0x590,out,2) == -EACCES);
    assert(rg_read(&c,0x20,4,0x592,out,2) == -EINVAL);
    phase = RG_VALID;
    assert(rg_read(&c,0x38,4,0x592,out,2) == -EBUSY);
    assert(!commands && !clears);
    phase = 0;
    assert(!rg_read(&c,0x38,4,0x592,out,2));
    assert(out[0] == 0x78 && out[1] == 0x56 && commands == 1 && clears == 1);
    for (fault=1; fault<=2; ++fault) {
        c.bus.failed = false;
        out[0] = out[1] = 0;
        phase = commands = clears = 0;
        assert(rg_read(&c,0x38,4,0x592,out,2) == -ETIMEDOUT);
        assert(c.bus.failed && !c.bus.lock && !out[0] && !out[1]);
        assert(rg_read(&c,0x38,4,0x592,out,2) == -EIO);
        assert(commands == 1 && clears == (fault == 2));
    }
}
"""
        self.run_c(code)

    def test_soc_windows(self):
        self.run_c(r"""
#include <assert.h>
#include <stdint.h>
#define __iomem
static unsigned perf[0x120/4], ap[0x200/4], mcu[0x100/4];
static unsigned reads, fault;
static unsigned readl(void *ptr)
{
    unsigned *reg = ptr;
    uintptr_t addr = (uintptr_t)ptr;
    if (addr >= (uintptr_t)perf && addr < (uintptr_t)(perf + 0x120/4)) {
        unsigned off = (reg - perf) * 4;
        assert(off < 0x80 || off == 0x84 || off == 0x88 || off == 0x8c || off == 0x110);
        if (off == 0x88 && ++reads == 2 && fault)
            return 0;
    } else {
        uintptr_t base = addr >= (uintptr_t)mcu && addr < (uintptr_t)(mcu + 64)
                         ? (uintptr_t)mcu : (uintptr_t)ap;
        unsigned off = addr - base;
        assert(off < 0x200);
        if (off >= 0x100)
            assert(base == (uintptr_t)ap && off != 0x160 && off != 0x19c);
        off %= 0x100;
        assert((off >= 0x54 && off <= 0x60) || (off >= 0x90 && off <= 0x9c));
        if (reg == mcu + 0x54/4 && ++reads == 2 && fault)
            return 1;
    }
    return *reg;
}
#include "soc.h"

int main(void)
{
    struct rg_frequency f;
    struct rg_lvts t;
    assert(rg_frequency_read(perf, &f) == -EHOSTDOWN);
    perf[0x84/4] = 1;
    perf[0x8c/4] = 1;
    assert(rg_frequency_read(perf, &f) == -EAGAIN);
    perf[0x8c/4] = 3;
    perf[0x88/4] = 32;
    assert(rg_frequency_read(perf, &f) == -ENODATA);
    perf[0x88/4] = 1;
    perf[31] = 800;
    perf[0x110/4] = 19;
    assert(!rg_frequency_read(perf, &f));
    assert(f.lut[31] == 800 && f.latency == 19 && f.index == 1 && f.status == 3);
    reads = 0;
    fault = 1;
    assert(rg_frequency_read(perf, &f) == -EAGAIN);
    fault = 0;
    assert(rg_lvts_read(ap, mcu, &t) == -ENODATA);
    for (unsigned i = 0; i < 11; i++) {
        unsigned *base = (i < 4 ? mcu : i < 8 ? ap : ap + 64) + i % 4;
        base[0x54/4] = 32001 + i;
        base[0x90/4] = 0x14000 + i;
    }
    assert(!rg_lvts_read(ap, mcu, &t));
    for (unsigned i = 0; i < 11; i++)
        assert(t.edata[i] == 32001 + i && t.msr[i] == 0x14000 + i);
    reads = 0;
    fault = 1;
    assert(rg_lvts_read(ap, mcu, &t) == -EAGAIN);
    fault = 0;
    unsigned edata, ready;
    ap[0x198/4] = 0x4000;
    assert(rg_lvts_read(ap, mcu, &t) == -ENODATA);
    assert(rg_lvts_validity(&t, &edata, &ready) == 0x3ff);
    assert(edata == 0x7ff && ready == 0x3ff);
    ap[0x198/4] = 0x1ffff;
    assert(rg_lvts_read(ap, mcu, &t) == -ENODATA);
}
""")

    def test_existing_adc_results(self):
        self.run_c(r"""
#include <assert.h>
#include "snapshot.h"
int main(void) {
    unsigned mv = 0;
    assert(!rg_adc_mv(RG_BATADC, 0xc000, &mv) && mv == 2700);
    assert(rg_adc_mv(RG_BATADC, 0x8002, &mv) == -ERANGE);
    assert(rg_adc_mv(RG_BATADC, 0xffff, &mv) == -ENODATA);
    assert(rg_adc_mv(RG_CHIP, 0x0640, &mv) == -EAGAIN);
    assert(rg_adc_mv(RG_VCORE, 0x8001, &mv) == -ERANGE);
    assert(rg_adc_mv(RG_VPROC, 0x8fff, &mv) == -ENODATA);
    assert(rg_adc_mv(RG_NTC_LOW, 0x8640, &mv) == -EACCES);
    assert(mv == 2700);
    assert(!rg_adc_mv(RG_VGPU, 0x8640, &mv) && mv == 703);
}
""")

    def test_manual_adc_strobes(self):
        source = (HERE / "pmif/rg500l-pmif.c").read_text()
        start = source[source.index("static int rg_bus_store("):
                       source.index("#ifdef RG_ADC_ONCE\nstatic ssize_t adc_once_store(")]
        self.run_c(r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include "once.h"
typedef uint32_t u32;
struct rg_bus { unsigned lock, failed; uintptr_t base; };
static struct rg_bus *rg_sample_bus(void *p) { return p; }
static int rg_ready(struct rg_bus *bus) { return bus->failed ? -EIO : 0; }
#define BIT(n) (1U << (n))
#define RG_ACCESS 0x880
#define RG_STATUS 0x8a8
#define RG_FSM 0xe
#define mutex_lock(p) assert(++*(p)==1)
#define mutex_unlock(p) assert(--*(p)==0)
#define usleep_range(a,b) assert((a) >= 1080 && (b) > (a))
static unsigned writes, busy, timeout, id, init, stale, bad;
static u32 readl(uintptr_t a) { assert(a==RG_STATUS); return busy ? 2 : 0; }
#define readl_poll_timeout(a,v,cond,delay,limit) \
    ((v)=readl(a), (cond) && !timeout ? 0 : -ETIMEDOUT)
static void writel(u32 v, uintptr_t a)
{
    const u32 expected[] = {1,0xe4001108,16,0xe4001108,1,0xe400110b,
                            2,0xe400110b,4,0xe400110b};
    assert(writes < 10 && a == (writes % 2 ? RG_ACCESS : RG_ACCESS + 4));
    assert(v == expected[writes++]);
}
static int fetch(void *ctx, unsigned reg, unsigned *out)
{
    const unsigned regs[] = {0x10b0,0x1090,0x10c4,0x10c6,0x10c8};
    (void)ctx;
    if (reg==0xa || reg==0xb) { *out=id; return 0; }
    if (reg==0xfa8) { *out=init; return 0; }
    for (unsigned i=0;i<5;i++) {
        if (regs[i]!=reg) continue;
        if (writes==2*i) *out=stale ? 0xc000 : 0;
        else {
            assert(writes==2*i+2);
            *out=bad ? 0 : (i ? 0x8640 : 0xc000);
        }
        return 0;
    }
    return -EINVAL;
}
""" + start + r"""
int main(void)
{
    struct rg_bus bus = {0};
    id=0x30; init=2;
    for (int mode=0;mode<7;mode++) {
        struct rg_once state = {0};
        bus.failed = writes = 0;
        id=mode==0 ? 0x31 : 0x30;
        init=mode==1 ? 0x0a : 2;
        stale=mode==2; busy=mode==3; timeout=mode==4; bad=mode==5;
        int expected[]={-ENODEV,-EHOSTDOWN,-EBUSY,-EBUSY,-ETIMEDOUT,-EAGAIN,0};
        assert(rg_convert_once(&state,&bus,fetch,rg_start_conversion)==expected[mode]);
        assert(state.error==expected[mode] && !bus.lock && bus.failed==timeout);
        assert(rg_convert_once(&state,&bus,fetch,rg_start_conversion)==-EALREADY);
        assert(writes==(mode<4 ? 0 : mode==6 ? 10 : 2));
        if (!state.error) assert(state.words[0]==0xc000 && state.words[4]==0x8640);
    }
}
""")

    def test_iio_once_expiry(self):
        self.run_c(r"""
#include <assert.h>
#include "once.h"
int main(void)
{
    struct rg_once frame = { .start_ns=5000000000ULL,
        .words={0xc000,0x8600,0x8620,0x8640,0x8660} };
    const unsigned values[]={2700,675,689,703,717};
    unsigned mv = 91;
    assert(rg_refresh_due(&frame,frame.start_ns));
    assert(rg_once_mv(&frame,RG_CHIP,frame.start_ns,&mv)==-ENODATA);
    frame.started = 1;
    frame.error = -EBUSY;
    assert(!rg_refresh_due(&frame,frame.start_ns+999999999));
    assert(rg_refresh_due(&frame,frame.start_ns+1000000000));
    frame.error = -EIO;
    assert(!rg_refresh_due(&frame,frame.start_ns+1000000000));
    assert(rg_once_mv(&frame,RG_BATADC,frame.start_ns,&mv)==-EIO);
    frame.error = 0;
    assert(rg_once_mv(&frame,RG_CHIP,frame.start_ns-1,&mv)==-EAGAIN);
    assert(rg_once_mv(&frame,RG_CHIP,frame.start_ns+1000000000,&mv)==-EAGAIN);
    assert(rg_once_mv(&frame,RG_NTC_LOW,frame.start_ns,&mv)==-EINVAL && mv==91);
    for (unsigned i=0;i<RG_CONVERSIONS;i++) {
        assert(!rg_once_mv(&frame,rg_conversions[i].result,frame.start_ns+999999999,&mv));
        assert(mv==values[i]);
    }
}
""")

    def test_live_adc_and_pmic_calibration(self):
        self.run_c(r"""
#include <assert.h>
#include "snapshot.h"

struct samples { unsigned data[8], next; };
static int fetch(void *ctx, unsigned reg, unsigned *out)
{
    struct samples *s = ctx;
    assert(reg == RG_BATADC && s->next < 8);
    *out = s->data[s->next++];
    return *out == 0x10000 ? -ETIMEDOUT : 0;
}
int main(void)
{
    unsigned mv = 0;
    struct samples s = { .data = {0xc000, 0xc000, 1, 0xc000} };
    assert(!rg_adc_fresh(&s, fetch, RG_BATADC, &mv) && mv == 2700 && s.next == 4);
    for (int ready = 0; ready <= 1; ready++) {
        s.next = 0;
        for (unsigned i = 0; i < 8; i++) s.data[i] = ready ? 0xc000 : 0;
        mv = 42;
        assert(rg_adc_fresh(&s, fetch, RG_BATADC, &mv) == -EAGAIN && mv == 42);
    }
    s = (struct samples){ .data = {0, 0xffff, 0xc000} };
    assert(rg_adc_fresh(&s, fetch, RG_BATADC, &mv) == -ENODATA && s.next == 2);
    s = (struct samples){ .data = {0, 0x10000, 0xc000} };
    assert(rg_adc_fresh(&s, fetch, RG_BATADC, &mv) == -ETIMEDOUT && s.next == 2);

    unsigned char tag[804] = {200}, record[28] = {0};
    const unsigned char *matched = 0;
    tag[67] = record[15] = 0xa5;
    assert(!rg_pmic_unit_cell(tag, sizeof(tag), record, sizeof(record), &matched));
    assert(matched == record + 16);
    record[15] ^= 1;
    matched = 0;
    assert(rg_pmic_unit_cell(tag, sizeof(tag), record, sizeof(record), &matched) == -ENODEV && !matched);
    assert(rg_pmic_unit_cell(tag, 800, record, sizeof(record), &matched) == -EINVAL);
    assert(rg_pmic_unit_cell(tag, sizeof(tag), record, 12, &matched) == -EINVAL);

    unsigned char cell[12] = {0, 0x72, 9, 64, 6, 64, 6, 64, 6, 64, 6, 0};
    struct rg_pmic_cal cal;
    int temp;
    for (unsigned i = 0; i < 4; i++) {
        cell[2] = 9;
        assert(!rg_pmic_parse(cell, 12, i, &cal));
        assert(!rg_pmic_temp(&cal, (1550*1800)>>12, &temp));
        assert(temp == (i ? 29660 : 29329));
        cell[2] = 137;
        assert(!rg_pmic_parse(cell, 12, i, &cal));
        assert(!rg_pmic_temp(&cal, (1550*1800)>>12, &temp));
        assert(temp == (i ? 44303 : 47315));
        assert(rg_pmic_temp(&cal, 1799, &temp) == -ERANGE);
        cell[4+2*i] = cell[3+2*i] = 0;
        assert(rg_pmic_parse(cell, 12, i, &cal) == -ENODATA);
    }
    assert(rg_pmic_parse(cell, 11, 0, &cal) == -EINVAL);
    assert(rg_pmic_parse(cell, 12, 4, &cal) == -EINVAL);
}
""")

    def test_rail_feedback(self):
        self.run_c(r"""
#include <assert.h>
#include "snapshot.h"
struct input { unsigned reads, first, value, last; };
static int fetch(void *ptr, unsigned reg, unsigned *value) {
    struct input *s = ptr;
    unsigned cmd;
    assert(!rg_read_request(4, reg, 1, &cmd));
    assert(rg_read_request(4, reg, 2, &cmd) == -EINVAL);
    assert(rg_read_request(5, reg, 1, &cmd) == -ENODEV);
    *value = !s->reads ? s->first : s->reads == 1 ? s->value : s->last;
    s->reads++;
    return *value > 255 ? -ETIMEDOUT : 0;
}
int main(void) {
    unsigned uv, cmd;
    assert(rg_read_request(4, 0x149f, 1, &cmd) == -EACCES);
    assert(rg_read_request(4, 0x1a1, 1, &cmd) == -EACCES);
    for (unsigned i=0;i<8;i++) {
        const struct rg_rail *r = &rg_rails[i];
        struct input s = {0, 0, 63, 0};
        assert(!rg_rail_read(&s, fetch, r, &uv) && !uv && s.reads == 1);
        s = (struct input){0, 1u << r->bit, 64, 1u << r->bit};
        assert(!rg_rail_read(&s, fetch, r, &uv) && uv == (i<5 ? 800000 : 900000));
        s.reads=0; s.last=0;
        assert(rg_rail_read(&s, fetch, r, &uv) == -EAGAIN);
        s.reads=0; s.value=256;
        assert(rg_rail_read(&s, fetch, r, &uv) == -ETIMEDOUT && s.reads == 2);
    }
}
""")

    def test_ntc_trim(self):
        self.run_c(r"""
#include <assert.h>
#include "snapshot.h"
static int fetch(void *ctx, unsigned reg, unsigned *value)
{
    unsigned *vals = ctx, cmd;
    assert(!rg_read_request(4, reg, 1, &cmd));
    assert(cmd == (0xc4000000U | reg));
    assert(rg_read_request(4, reg, 2, &cmd) == -EINVAL);
    assert(rg_read_request(4, reg+1, 1, &cmd) == -EACCES);
    if (reg == 0x11f8) *value = vals[0];
    else if (reg == 0x11d2) *value = vals[1];
    else if (reg == 0x11d4) *value = vals[2];
    else return -EINVAL;
    return *value > 255 ? -ETIMEDOUT : 0;
}
int main(void)
{
    unsigned values[3] = {20, 1, 0}, result[3];
    assert(!rg_ntc_trim(values, fetch, result));
    assert(result[0] == 20 && result[1] == 1 && !result[2]);
    values[1] = 256;
    assert(rg_ntc_trim(values, fetch, result) == -ETIMEDOUT);
    values[0] = values[1] = 0;
    assert(rg_ntc_trim(values, fetch, result) == -ENODATA);
    values[0] = values[1] = values[2] = 255;
    assert(rg_ntc_trim(values, fetch, result) == -ENODATA);
}
""")

    def test_calendar_commit_stops_on_error(self):
        self.run_c(r"""
#include <assert.h>
#include "snapshot.h"
static unsigned mode, written, fail_at, busy;
static const unsigned regs[]={0x50d,0x592,0x594,0x596,0x598,0x59a,0x59c,0x59e,0x5c2,0x50d};
static const unsigned vals[]={0xa0,56,34,12,24,0x103,12,58,1,0xa1};
static int get(void *c,unsigned reg,unsigned *v) {
    (void)c;
    if (reg==0x50d) *v=mode;
    else if (reg==0x588) *v=busy;
    else {assert(reg==0x59a); *v=0x103;}
    return 0;
}
static int put(void *c,unsigned reg,unsigned v) {
    (void)c;
    assert(written<10 && reg==regs[written] && v==vals[written]);
    if (++written==fail_at) return -ETIMEDOUT;
    if (reg==0x50d) mode=v;
    return 0;
}
int main(void) {
    struct rg_calendar tm={2026,12,24,12,34,56};
    int started;
    for (fail_at=0;fail_at<=10;fail_at++) {
        written=0;mode=0xa1;
        int rc=rg_calendar_stage(0,get,put,&tm,&started);
        assert(started && written==(fail_at?fail_at:10) && rc==(fail_at?-ETIMEDOUT:0));
    }
    mode=0xa1;busy=64;written=0;
    assert(rg_calendar_stage(0,get,put,&tm,&started)==-EBUSY && !started && !written);
    busy=0;mode=0xa0;
    assert(rg_calendar_stage(0,get,put,&tm,&started)==-EACCES && !started && !written);
    tm.day=32;
    assert(rg_calendar_stage(0,get,put,&tm,&started)==-EINVAL && !started && !written);
}
""")

    def test_commands_and_rollover(self):
        code = r"""
#include <assert.h>
#include <stddef.h>
#include "snapshot.h"

struct input {
    unsigned high, low, locked, id_reads, unstable;
    unsigned regs[7], after, attempts, fail, unlock;
};

static int sample(void *ptr, unsigned reg, unsigned *out)
{
    struct input *p = ptr;
    if (reg == p->fail) return -ETIMEDOUT;
    if (reg == 0xa) *out = p->low ^ (++p->id_reads == 2 && p->unstable);
    else if (reg == 0xb) *out = p->high;
    else if (reg == RG_RTC_PROT) *out = p->unlock && p->attempts ? 0 : p->locked;
    else if (reg == RG_RTC_FIRST) {
        p->attempts++;
        *out = p->attempts % 2 ? p->regs[0] : p->after;
        if (p->attempts == 2 && p->after == 0) {
            p->regs[0] = 0;
            p->regs[1] = 12;
        }
    } else {
        assert(reg <= RG_RTC_LAST && reg > RG_RTC_FIRST && !(reg & 1));
        *out = p->regs[(reg - RG_RTC_FIRST) / 2];
    }
    return 0;
}

int main(void)
{
    unsigned cmd = 0, id = 0;
    assert(!rg_read_request(4, 0xb, 1, &cmd) && cmd == 0xc400000bU);
    assert(!rg_read_request(4, 0x592, 2, &cmd) && cmd == 0xc4010592U);
    assert(!rg_read_request(4, 0x59e, 2, &cmd) && cmd == 0xc401059eU);
    assert(rg_read_request(5, 0xb, 1, &cmd) == -ENODEV);
    assert(rg_read_request(4, 0xa, 2, &cmd) == -EINVAL);
    assert(rg_read_request(4, 0x590, 2, &cmd) == -EACCES);
    assert(rg_read_request(4, 0x593, 2, &cmd) == -EACCES);
    assert(rg_read_request(4, 0x5a0, 2, &cmd) == -EACCES);
    const unsigned addresses[] = {0x10b0, 0x1090, 0x10c4, 0x10c6, 0x10c8};
    for (unsigned i=0; i<5; i++) {
        assert(!rg_read_request(4, addresses[i], 2, &cmd));
        assert(cmd == (0xc4010000U | addresses[i]));
        assert(rg_read_request(4, addresses[i], 1, &cmd) == -EINVAL);
    }
    assert(!rg_read_request(4, 0xfa8, 1, &cmd) && cmd == 0xc4000fa8U);
    assert(rg_read_request(4, 0xfa8, 2, &cmd) == -EINVAL);
    assert(rg_read_request(4, 0xfab, 1, &cmd) == -EACCES);
    assert(rg_read_request(4, 0xfac, 1, &cmd) == -EACCES);
    assert(rg_read_request(4, 0x1108, 1, &cmd) == -EACCES);
    assert(rg_read_request(4, 0x110b, 1, &cmd) == -EACCES);
    assert(rg_read_request(4, 0x1108, 2, &cmd) == -EACCES);
    assert(rg_read_request(4, 0x110b, 2, &cmd) == -EACCES);
    assert(rg_read_request(4, 0x50d, 0, &cmd) == -EINVAL);
    struct input p = { .high=0x30, .low=0x10, .regs={59,11,10,28,0,2,58} };
    struct rg_calendar c = {0};
    assert(!rg_chip(&p, sample, &id) && id == 0x3010);
    p.low = 0x20;
    assert(!rg_chip(&p, sample, &id) && id == 0x3020);
    p.high = 0x35;
    assert(rg_chip(&p, sample, &id) == -ENODEV && id == 0x3520);
    p.high = 0x30; p.low = 0x30; p.id_reads = 0;
    assert(!rg_chip(&p, sample, &id) && id == 0x3030 && p.id_reads == 2);
    p.id_reads = 0; p.unstable = 1;
    assert(rg_chip(&p, sample, &id) == -EAGAIN);
    p.unstable = 0; p.low = 0x31;
    assert(rg_chip(&p, sample, &id) == -ENODEV);
    p.high = 0x30; p.low=0xff;
    assert(rg_chip(&p, sample, &id) == -ENODEV);
    p.fail = 0xb;
    assert(rg_chip(&p, sample, &id) == -ETIMEDOUT);
    p.fail = 0;
    assert(rg_calendar_read(&p, sample, &c) == -EACCES && p.attempts == 0);
    p.locked = 1;
    assert(!rg_calendar_read(&p, sample, &c));
    assert(c.year == 2026 && c.month == 2 && c.day == 28);
    assert(c.hour == 10 && c.minute == 12 && c.second == 0 && p.attempts == 4);
    p.fail=0x596;
    assert(rg_calendar_read(&p, sample, &c) == -ETIMEDOUT);
    p.fail=0; p.attempts=0; p.after=1;
    assert(rg_calendar_read(&p, sample, &c) == -EAGAIN && p.attempts == 4);
    p.after=0; p.regs[3]=29;
    assert(rg_calendar_read(&p, sample, &c) == -ENODATA);
    p.regs[6]=32;
    assert(!rg_calendar_read(&p, sample, &c) && c.year == 2000 && c.day == 29);
    p.regs[3]=30;
    assert(rg_calendar_read(&p, sample, &c) == -ENODATA && c.day == 29);
    p.regs[5]=4; p.regs[3]=31;
    assert(rg_calendar_read(&p, sample, &c) == -ENODATA);
    p.regs[3]=28;
    p.regs[5]=13;
    assert(rg_calendar_read(&p, sample, &c) == -ENODATA);
    p.regs[5]=12; p.regs[6]=0;
    assert(rg_calendar_read(&p, sample, &c) == -ENODATA);
    p.regs[6]=127;
    assert(!rg_calendar_read(&p, sample, &c) && c.year == 2095);
    p.regs[6]=0xffff;
    assert(rg_calendar_read(&p, sample, &c) == -ENODATA);
    p.regs[6]=58; p.attempts=0; p.locked=0xff;
    assert(rg_calendar_read(&p, sample, &c) == -EACCES && !p.attempts);
    p.locked=1; p.unlock=1;
    assert(rg_calendar_read(&p, sample, &c) == -EACCES && p.attempts == 2);
    assert(c.year == 2095);
}
"""
        self.run_c(code)

    @staticmethod
    def run_c(code):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            exe = Path(tmp) / "test"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", HERE / "pmif",
                            "-x", "c", "-", "-o", exe], input=code, text=True, check=True,
                           env=dict(PATH=os.environ["PATH"], TMPDIR=tmp))
            subprocess.run([exe], check=True, cwd=tmp)


class Demand(unittest.TestCase):
    def test_latched_results_and_transitions(self):
        Snapshot().run_c(r"""
#include <assert.h>
#define RG_ADC_DEMAND
#define usleep_range(a,b) assert((a)>=1080 && (b)>(a))
#include "once.h"
static int count, starts, mode;
static int fetch(void *ctx, unsigned reg, unsigned *out)
{
    (void)ctx;
    if (reg==10 || reg==11) { *out=0x30;return 0; }
    if (reg==RG_ADC_INIT) { *out=2;return 0; }
    unsigned phase=count++ % 3;
    *out=reg==RG_BATADC ? 0xc000 : 0x8640;
    if(mode==1 && phase==1) *out=0;
    if(mode==2 && phase==2) (*out)++;
    if(mode==3 && phase==1) return -EIO;
    if(mode==4 && phase==2) *out=0;
    return 0;
}
static int start(void *ctx, unsigned i)
{
    (void)ctx;
    assert(i==(unsigned)starts++);
    return 0;
}
int main(void)
{
    int result[]={-ESTALE,0,0,-EIO,-EAGAIN};
    for(mode=0;mode<5;mode++){
        struct rg_once sample={0};
        unsigned mv=17;
        starts=count=0;
        assert(rg_convert_once(&sample,0,fetch,start)==result[mode]);
        assert(starts==(result[mode] ? 1:5));
        assert(rg_once_mv(&sample,RG_CHIP,1,&mv)==result[mode]);
        assert(mv==(result[mode] ? 17:703));
        assert(rg_refresh_due(&sample,1000000000)==(mode<3));
    }
}
""")
