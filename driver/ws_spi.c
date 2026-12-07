#include "ws_spi.h"

#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <linux/spi/spidev.h>

struct ws_strip {
    int fd;
    unsigned k;            /* SPI bits per LED bit */
    uint32_t spi_hz;
    ws_timing actual;
    size_t reset_bytes;    /* zero bytes that make up the reset low time */
    size_t bufsiz;         /* spidev transfer limit, 0 if unknown */
    uint8_t *buf;
    size_t buf_cap;
    uint8_t lut[256][WS_K_MAX];  /* data byte -> k SPI bytes */
};

static __thread char ws_errbuf[256];

static void set_error(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(ws_errbuf, sizeof ws_errbuf, fmt, ap);
    va_end(ap);
}

const char *ws_error(void)
{
    return ws_errbuf;
}

/* ---- presets ----------------------------------------------------------- */

static const struct {
    const char *name;
    ws_timing timing;
} presets[] = {
    /* name            t0h   t1h  period reset */
    { "ws2815",      { 300,  900, 1250,  300 } },
    { "ws2813",      { 375,  875, 1250,  300 } },
    { "ws2812b",     { 300,  800, 1250,  300 } },
    { "ws2812",      { 350,  700, 1250,  300 } },
    { "ws2811",      { 250,  600, 1250,  300 } },
    { "ws2811-400k", { 500, 1200, 2500,  300 } },
    { "sk6812",      { 300,  600, 1200,  300 } },
};
#define N_PRESETS (sizeof presets / sizeof presets[0])

int ws_preset(const char *name, ws_timing *out)
{
    for (size_t i = 0; i < N_PRESETS; i++) {
        if (strcmp(name, presets[i].name) == 0) {
            *out = presets[i].timing;
            return 0;
        }
    }
    set_error("unknown preset '%s'", name);
    return -1;
}

const char *ws_preset_name(int index)
{
    if (index < 0 || (size_t)index >= N_PRESETS)
        return NULL;
    return presets[index].name;
}

/* ---- timing -> SPI ----------------------------------------------------- */

/* Number of SPI bits held high for a wanted high time, given the SPI bit
 * length. Always leaves at least one high and one low SPI bit. */
static unsigned high_bits(double want_ns, double bit_ns, unsigned k)
{
    long n = (long)(want_ns / bit_ns + 0.5);
    if (n < 1)
        n = 1;
    if (n > (long)k - 1)
        n = (long)k - 1;
    return (unsigned)n;
}

static double dabs(double v)
{
    return v < 0 ? -v : v;
}

/* Shared by ws_plan and ws_open; also returns the high-bit counts. */
static int plan(const ws_timing *w, unsigned k, uint32_t spi_hz,
                ws_timing *actual, unsigned *k_out, uint32_t *hz_out,
                unsigned *h0_out, unsigned *h1_out)
{
    if (!w || w->period_ns == 0 || w->t0h_ns == 0 ||
        w->t0h_ns >= w->t1h_ns || w->t1h_ns >= w->period_ns) {
        set_error("invalid timing: need 0 < t0h < t1h < period");
        return -1;
    }
    if (k != 0 && (k < WS_K_MIN || k > WS_K_MAX)) {
        set_error("k must be %d..%d (or 0 for automatic)", WS_K_MIN, WS_K_MAX);
        return -1;
    }

    if (k == 0 && spi_hz != 0) {
        /* Clock forced: use as many SPI bits as fit one LED bit. */
        long n = (long)((double)w->period_ns * spi_hz / 1e9 + 0.5);
        if (n < WS_K_MIN || n > WS_K_MAX) {
            set_error("SPI clock %u Hz gives %ld SPI bits per LED bit, "
                      "need %d..%d", spi_hz, n, WS_K_MIN, WS_K_MAX);
            return -1;
        }
        k = (unsigned)n;
    } else if (k == 0) {
        /* Pick the k that reproduces both high times most closely.
         * On a tie the smaller k wins: fewer bytes per frame. */
        double best = -1;
        for (unsigned c = WS_K_MIN; c <= WS_K_AUTO_MAX; c++) {
            double bit = (double)w->period_ns / c;
            unsigned a = high_bits(w->t0h_ns, bit, c);
            unsigned b = high_bits(w->t1h_ns, bit, c);
            if (b <= a)
                continue;
            double err = dabs(a * bit - w->t0h_ns) + dabs(b * bit - w->t1h_ns);
            if (best < 0 || err < best - 1e-6) {
                best = err;
                k = c;
            }
        }
    }

    if (spi_hz == 0)
        spi_hz = (uint32_t)((double)k * 1e9 / w->period_ns + 0.5);

    double bit_ns = 1e9 / spi_hz;
    unsigned h0 = high_bits(w->t0h_ns, bit_ns, k);
    unsigned h1 = high_bits(w->t1h_ns, bit_ns, k);
    if (h1 <= h0) {
        set_error("cannot tell 0 and 1 apart with k=%u at %u Hz; "
                  "use a larger k or a faster clock", k, spi_hz);
        return -1;
    }

    if (actual) {
        actual->t0h_ns = (uint32_t)(h0 * bit_ns + 0.5);
        actual->t1h_ns = (uint32_t)(h1 * bit_ns + 0.5);
        actual->period_ns = (uint32_t)(k * bit_ns + 0.5);
        actual->reset_us = w->reset_us;
    }
    if (k_out)
        *k_out = k;
    if (hz_out)
        *hz_out = spi_hz;
    if (h0_out)
        *h0_out = h0;
    if (h1_out)
        *h1_out = h1;
    return 0;
}

int ws_plan(const ws_timing *wanted, unsigned k, uint32_t spi_hz,
            ws_timing *actual, unsigned *k_out, uint32_t *spi_hz_out)
{
    return plan(wanted, k, spi_hz, actual, k_out, spi_hz_out, NULL, NULL);
}

/* One data byte becomes 8*k SPI bits = k SPI bytes, MSB first. */
static void build_lut(ws_strip *s, unsigned h0, unsigned h1)
{
    memset(s->lut, 0, sizeof s->lut);
    for (unsigned v = 0; v < 256; v++) {
        unsigned pos = 0;
        for (int bit = 7; bit >= 0; bit--) {
            unsigned high = ((v >> bit) & 1) ? h1 : h0;
            for (unsigned i = 0; i < high; i++)
                s->lut[v][(pos + i) / 8] |= 0x80 >> ((pos + i) % 8);
            pos += s->k;
        }
    }
}

static size_t read_bufsiz(void)
{
    unsigned long v = 0;
    FILE *f = fopen("/sys/module/spidev/parameters/bufsiz", "r");
    if (!f)
        return 0;
    if (fscanf(f, "%lu", &v) != 1)
        v = 0;
    fclose(f);
    return (size_t)v;
}

/* ---- open / write / close ---------------------------------------------- */

ws_strip *ws_open(const char *device, const ws_timing *timing,
                  unsigned k, uint32_t spi_hz)
{
    ws_timing actual;
    unsigned h0, h1;

    if (plan(timing, k, spi_hz, &actual, &k, &spi_hz, &h0, &h1) != 0)
        return NULL;

    ws_strip *s = calloc(1, sizeof *s);
    if (!s) {
        set_error("out of memory");
        return NULL;
    }
    s->k = k;
    s->spi_hz = spi_hz;
    s->actual = actual;
    /* Round the reset time up to whole SPI bytes. */
    s->reset_bytes = (size_t)((double)timing->reset_us * spi_hz / 8e6) + 1;
    s->bufsiz = read_bufsiz();
    build_lut(s, h0, h1);

    s->fd = open(device, O_WRONLY | O_CLOEXEC);
    if (s->fd < 0) {
        set_error("cannot open %s: %s", device, strerror(errno));
        free(s);
        return NULL;
    }

    uint8_t mode = SPI_MODE_0;
    uint8_t bits = 8;
    if (ioctl(s->fd, SPI_IOC_WR_MODE, &mode) < 0 ||
        ioctl(s->fd, SPI_IOC_WR_BITS_PER_WORD, &bits) < 0 ||
        ioctl(s->fd, SPI_IOC_WR_MAX_SPEED_HZ, &spi_hz) < 0) {
        set_error("cannot configure %s: %s", device, strerror(errno));
        close(s->fd);
        free(s);
        return NULL;
    }
    return s;
}

void ws_actual(const ws_strip *s, ws_timing *actual,
               unsigned *k, uint32_t *spi_hz)
{
    if (actual)
        *actual = s->actual;
    if (k)
        *k = s->k;
    if (spi_hz)
        *spi_hz = s->spi_hz;
}

int ws_write(ws_strip *s, const uint8_t *data, size_t len)
{
    /*
     * The frame is: reset, data, reset.
     *
     * MOSI may sit high while the bus is idle (it does on the Raspberry Pi).
     * The strip takes that rising edge as the start of a bit, which would
     * shift the whole next frame. The reset in front throws that stray bit
     * away before the data starts; the reset behind latches the frame.
     */
    size_t total = s->reset_bytes + len * s->k + s->reset_bytes;

    if (s->bufsiz && total > s->bufsiz) {
        set_error("frame needs %zu SPI bytes but spidev.bufsiz is %zu; "
                  "add spidev.bufsiz=%zu or more to the kernel command line",
                  total, s->bufsiz, total);
        return -EMSGSIZE;
    }

    if (total > s->buf_cap) {
        uint8_t *nb = realloc(s->buf, total);
        if (!nb) {
            set_error("out of memory");
            return -ENOMEM;
        }
        s->buf = nb;
        s->buf_cap = total;
    }

    memset(s->buf, 0, s->reset_bytes);
    uint8_t *p = s->buf + s->reset_bytes;
    for (size_t i = 0; i < len; i++) {
        memcpy(p, s->lut[data[i]], s->k);
        p += s->k;
    }
    memset(p, 0, s->reset_bytes);

    /* One transfer, so the kernel clocks it out without a gap. */
    struct spi_ioc_transfer tr;
    memset(&tr, 0, sizeof tr);
    tr.tx_buf = (unsigned long)s->buf;
    tr.len = (uint32_t)total;
    tr.speed_hz = s->spi_hz;
    tr.bits_per_word = 8;

    if (ioctl(s->fd, SPI_IOC_MESSAGE(1), &tr) < 0) {
        int e = errno;
        set_error("SPI transfer failed: %s", strerror(e));
        return -e;
    }
    return 0;
}

void ws_close(ws_strip *s)
{
    if (!s)
        return;
    close(s->fd);
    free(s->buf);
    free(s);
}
