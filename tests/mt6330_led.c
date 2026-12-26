#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <string.h>

#include "leds.h"

#define NREGS 0x2300

struct reg_write {
	unsigned reg;
	unsigned value;
};

struct mock {
	unsigned regs[NREGS];
	unsigned fail_read_reg;
	unsigned fail_write_reg;
	struct reg_write trace[16];
	unsigned writes;
};

static int mock_read(void *ctx, unsigned reg, unsigned *value)
{
	struct mock *m = ctx;

	assert(reg < NREGS);
	if (reg == m->fail_read_reg) {
		m->fail_read_reg = 0;
		return -EIO;
	}
	sched_yield();
	*value = m->regs[reg];
	return 0;
}

static int mock_write(void *ctx, unsigned reg, unsigned value)
{
	struct mock *m = ctx;

	assert(reg < NREGS);
	if (reg == m->fail_write_reg) {
		m->fail_write_reg = 0;
		return -EIO;
	}
	sched_yield();
	m->regs[reg] = value;
	if (m->writes < sizeof(m->trace) / sizeof(m->trace[0]))
		m->trace[m->writes] = (struct reg_write){ reg, value };
	m->writes++;
	return 0;
}

static void reset(struct mock *m)
{
	memset(m, 0, sizeof(*m));
	for (unsigned i = 0; i < NREGS; i++)
		m->regs[i] = 0xff;
}

static void expect(struct mock *m, unsigned reg, unsigned mask, unsigned value)
{
	assert((m->regs[reg] & mask) == value);
}

static void expect_writes(const struct mock *m, const struct reg_write *expected,
			  unsigned count)
{
	assert(m->writes == count);
	for (unsigned i = 0; i < count; i++) {
		assert(m->trace[i].reg == expected[i].reg);
		assert(m->trace[i].value == expected[i].value);
	}
}

static void test_map(void)
{
	struct rg_led_regs r;

	assert(rg_led_regs(0, &r) == -EINVAL);
	assert(rg_led_regs(4, &r) == -EINVAL);
	assert(rg_led_regs(1, &r) == 0);
	assert(r.mode == 0x2220 && r.duty == 0x220f);
	assert(r.freq_lo == 0x220d && r.freq_hi == 0x220e);
	assert(r.current_reg == 0x2288 && r.bit_lo == 0x04 && r.bit_hi == 0x40);
	assert(rg_led_regs(2, &r) == 0);
	assert(r.mode == 0x2221 && r.duty == 0x2215);
	assert(r.current_reg == 0x2289 && r.bit_lo == 0x02 && r.bit_hi == 0x20);
	assert(rg_led_regs(3, &r) == 0);
	assert(r.mode == 0x221f && r.duty == 0x2209);
	assert(r.freq_lo == 0x2207 && r.freq_hi == 0x2208);
	assert(r.current_reg == 0x228a && r.bit_lo == 0x01 && r.bit_hi == 0x10);
	assert(rg_led_reg(0x10c) && rg_led_reg(0x218e));
	assert(rg_led_reg(0x228b) && rg_led_reg(0x228c));
	assert(!rg_led_reg(0x2222) && !rg_led_reg(0x2286) && !rg_led_reg(0x228d));
}

static void test_off_on(void)
{
	struct mock m;
	struct rg_led_regs r;
	struct rg_led_ops ops = { .read = mock_read, .write = mock_write, .ctx = &m };

	reset(&m);
	assert(rg_led_regs(1, &r) == 0);
	/* Warm handoff: both channel 1 gates are on; mode and current differ
	 * from the factory defaults. Other channels' gate bits must survive. */
	m.regs[r.enable_lo] = 0xe7;
	m.regs[r.enable_hi] = 0x75;
	m.regs[r.mode] = 0xa5;
	m.regs[r.current_reg] = 0x3a;
	assert(rg_led_init(&ops, 1) == 0);
	const struct reg_write warm[] = {
		{ r.global, 0xdf }, { r.gate, 0xfd },
		{ r.enable_lo, 0xe3 }, { r.enable_hi, 0x35 },
		{ r.mode, 0x25 },
		{ r.enable_lo, 0xe7 }, { r.enable_hi, 0x75 },
		{ r.current_reg, 0xfa },
		{ r.freq_lo, 0 }, { r.freq_hi, 0 }, { r.duty, 0 },
		{ r.enable_lo, 0xe3 }, { r.enable_hi, 0x35 },
	};
	expect_writes(&m, warm, sizeof(warm) / sizeof(warm[0]));
	expect(&m, r.global, 1U << 5, 0);
	expect(&m, r.gate, 1U << 1, 0);
	expect(&m, r.mode, 0xc0, 0);
	expect(&m, r.current_reg, 0xe0, 7 << 5);
	expect(&m, r.freq_lo, 0xff, 0);
	expect(&m, r.freq_hi, 0xff, 0);
	expect(&m, r.duty, 0xff, 0);
	expect(&m, r.enable_lo, r.bit_lo, 0);
	expect(&m, r.enable_hi, r.bit_hi, 0);

	/* Factory set_ISINK(1), then hw_brightness(). Mode stays as probed. */
	m.writes = 0;
	assert(rg_led_set(&ops, 1, 100) == 0);
	assert(m.writes == 3);
	assert(m.trace[0].reg == r.enable_lo && m.trace[1].reg == r.enable_hi);
	assert(m.trace[2].reg == r.duty);
	expect(&m, r.mode, 0xc0, 0);
	assert(rg_led_get(&ops, 1) == 100);

	m.writes = 0;
	assert(rg_led_set(&ops, 1, 200) == 0);
	assert(m.writes == 1 && m.trace[0].reg == r.duty);
	assert(rg_led_get(&ops, 1) == 200);

	m.regs[r.current_reg] = 0x1f;
	m.writes = 0;
	assert(rg_led_set(&ops, 1, 0) == 0);
	const struct reg_write off[] = {
		{ r.current_reg, 0xff }, { r.freq_lo, 0 }, { r.freq_hi, 0 },
		{ r.duty, 0 }, { r.enable_lo, 0xe3 }, { r.enable_hi, 0x35 },
	};
	expect_writes(&m, off, sizeof(off) / sizeof(off[0]));
	expect(&m, r.current_reg, 0xff, 0xff);
	expect(&m, r.enable_lo, r.bit_lo, 0);
	expect(&m, r.enable_hi, r.bit_hi, 0);
	assert(rg_led_get(&ops, 1) == 0);
}

static void test_error_retry(void)
{
	struct mock m;
	struct rg_led_regs r;
	struct rg_led_ops ops = { .read = mock_read, .write = mock_write, .ctx = &m };

	reset(&m);
	assert(rg_led_regs(2, &r) == 0);
	/* If disabling the second gate fails, mode must remain untouched. */
	m.fail_write_reg = r.enable_hi;
	assert(rg_led_init(&ops, 2) == -EIO);
	expect(&m, r.enable_lo, r.bit_lo, 0);
	expect(&m, r.enable_hi, r.bit_hi, r.bit_hi);
	expect(&m, r.mode, 0xc0, 0xc0);
	assert(rg_led_init(&ops, 2) == 0);
	/* A failed second gate leaves the first enabled, but gives no light. */
	m.regs[r.duty] = 24;
	m.fail_write_reg = r.enable_hi;
	assert(rg_led_set(&ops, 2, 77) == -EIO);
	expect(&m, r.enable_lo, r.bit_lo, r.bit_lo);
	expect(&m, r.enable_hi, r.bit_hi, 0);
	assert(rg_led_get(&ops, 2) == 0);

	/* Completing the gates exposes the old duty if the duty write fails. */
	m.writes = 0;
	m.fail_write_reg = r.duty;
	assert(rg_led_set(&ops, 2, 77) == -EIO);
	assert(m.writes == 1 && m.trace[0].reg == r.enable_hi);
	assert(rg_led_get(&ops, 2) == 24);
	m.writes = 0;
	assert(rg_led_set(&ops, 2, 77) == 0);
	assert(m.writes == 1 && m.trace[0].reg == r.duty);
	assert(rg_led_get(&ops, 2) == 77);

	const unsigned readback[] = { r.enable_lo, r.enable_hi, r.duty };
	for (unsigned i = 0; i < sizeof(readback) / sizeof(readback[0]); i++) {
		m.fail_read_reg = readback[i];
		assert(rg_led_get(&ops, 2) == -EIO);
	}
	assert(rg_led_get(&ops, 2) == 77);

	m.fail_write_reg = r.enable_hi;
	assert(rg_led_set(&ops, 2, 0) == -EIO);
	expect(&m, r.enable_lo, r.bit_lo, 0);
	expect(&m, r.enable_hi, r.bit_hi, r.bit_hi);
	assert(rg_led_get(&ops, 2) == 0);
	assert(rg_led_set(&ops, 2, 0) == 0);
	expect(&m, r.enable_hi, r.bit_hi, 0);
}

struct shared {
	struct rg_led_ops ops;
	pthread_mutex_t *lock;
	unsigned id;
};

static void *worker(void *ctx)
{
	struct shared *s = ctx;

	for (unsigned i = 1; i <= 200; i++) {
		pthread_mutex_lock(s->lock);
		assert(rg_led_set(&s->ops, s->id, i) == 0);
		pthread_mutex_unlock(s->lock);
	}
	return NULL;
}

static void test_serialized_channels(void)
{
	struct mock m;
	struct rg_led_regs a, b;
	pthread_mutex_t lock;
	struct shared one = { .ops = { .read = mock_read, .write = mock_write, .ctx = &m }, .lock = &lock, .id = 1 };
	struct shared two = { .ops = { .read = mock_read, .write = mock_write, .ctx = &m }, .lock = &lock, .id = 2 };
	pthread_t t1, t2;

	reset(&m);
	assert(rg_led_init(&one.ops, 1) == 0);
	assert(rg_led_init(&two.ops, 2) == 0);
	assert(rg_led_regs(1, &a) == 0);
	assert(rg_led_regs(2, &b) == 0);
	pthread_mutex_init(&lock, NULL);
	pthread_create(&t1, NULL, worker, &one);
	pthread_create(&t2, NULL, worker, &two);
	pthread_join(t1, NULL);
	pthread_join(t2, NULL);
	pthread_mutex_destroy(&lock);
	expect(&m, a.enable_lo, a.bit_lo, a.bit_lo);
	expect(&m, a.enable_hi, a.bit_hi, a.bit_hi);
	expect(&m, b.enable_lo, b.bit_lo, b.bit_lo);
	expect(&m, b.enable_hi, b.bit_hi, b.bit_hi);
	assert((m.regs[a.duty] & 0xff) != 0);
	assert((m.regs[b.duty] & 0xff) != 0);
}

int main(void)
{
	test_map();
	test_off_on();
	test_error_retry();
	test_serialized_channels();
	return 0;
}
