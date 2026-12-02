/*
 * ps_server_m4.c -- Milestone 4 PS server (embedded Linux): PC -> board -> PC tracking.
 *
 * The PC owns the recording and cuts the 1 ms windows; the board owns the tracking loops.
 * This file is the Linux twin of main_stage3b.c: the per-epoch register sequence, FIX 1 and FIX 2
 * and the loop maths are copied from epoch_write_config() / epoch_update_channel() there, so the
 * same hardware gives the same numbers whether the samples come from an SD card or from a socket.
 *
 * Differences from ps_server_stage3b.c (the Milestone 3 Linux server):
 *   - carries main_stage3b.c's FIX 1 / FIX 2 (the old server still read the NCO code phase back);
 *   - the PC sends each channel's initial code phase (chips, double) -- the board no longer
 *     re-derives the sample offset, so FS/F_CODE can no longer drift apart between the two ends;
 *   - run length comes from the header, not a #define;
 *   - telemetry is richer: the quantities the PC needs for pseudoranges (code phase and carrier
 *     phase at the window start) plus all six correlator outputs;
 *   - the server loops, so several runs (e.g. two 4-satellite passes) need no restart.
 *
 * WIRE FORMAT (little endian, no padding):
 *   PC -> board  header   : "GPSM", u32 version(=2), u32 n_sats(=4), u32 n_epochs                  16 B
 *   PC -> board  per sat  : i32 prn, i32 pad, f64 fd0 (Hz), f64 cp0 (chips at window sample 0)     24 B x 4
 *   PC -> board  per epoch: 4 windows x 4000 samples x (int8 I, int8 Q), channel-major           32000 B
 *   board -> PC  per epoch: 4 x telemetry, channel order                                          48 B x 4
 *     telemetry: u32 ep, u32 carrier_phase0, f64 fd_used, f64 cp_used, f32 Ip,Qp,Ie,Qe,Il,Ql
 *       fd_used / cp_used / carrier_phase0 = the values programmed into the NCOs for THIS window.
 *
 * Build : gcc -O2 -o ps_server_m4 ps_server_m4.c -lm
 * Run   : sudo ./ps_server_m4 0x1e000000        (DMA buffer physical address, as in Milestone 3)
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
#include <math.h>
#include <fcntl.h>
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <time.h>

#define PORT          8080
#define CONFIG_BASE   0x40000000u
#define DMA_BASE      0x40400000u
#define CH_STRIDE     0x100
#define REG_IRQ_STATUS  0x80
#define REG_EPOCH_COUNT 0x84

#define F_CODE   1.023e6
#define FS       4.0e6
#define N_CHIPS  1023
#define N_1MS    4000
#define B_FLL      5.0
#define B_PLL      15.0
#define B_DLL      1.0
#define FLL_EPOCHS 50
#define T_EPOCH    1.0e-3
#define CORR_DIV   131072000.0

#define MM2S_DMACR  0x00
#define MM2S_DMASR  0x04
#define MM2S_SA     0x18
#define MM2S_LENGTH 0x28

typedef struct { double code_phase, fd; uint32_t carrier_phase; double prev_Ip, prev_Qp, err_prev; int ch_lock; int prn; } chan_t;

static volatile uint32_t *cfg, *dma;
static uint32_t *dma_words;
static uint32_t dma_phys;

static void init_hw(uint32_t phys)
{
    int fd = open("/dev/mem", O_RDWR | O_SYNC);
    if (fd < 0) { perror("open /dev/mem"); exit(1); }
    cfg = mmap(NULL, 65536, PROT_READ | PROT_WRITE, MAP_SHARED, fd, CONFIG_BASE);
    dma = mmap(NULL, 65536, PROT_READ | PROT_WRITE, MAP_SHARED, fd, DMA_BASE);
    dma_words = mmap(NULL, 1 << 20, PROT_READ | PROT_WRITE, MAP_SHARED, fd, phys);
    if (cfg == MAP_FAILED || dma == MAP_FAILED || dma_words == MAP_FAILED) { perror("mmap"); exit(1); }
    dma_phys = phys;
}
static inline void wr(uint32_t off, uint32_t v) { cfg[off / 4] = v; }
static inline uint32_t rd(uint32_t off)         { return cfg[off / 4]; }
static inline double rds(uint32_t off)          { return (double)(int32_t)rd(off) / CORR_DIV; }

static int read_all(int s, void *buf, size_t n)
{
    size_t t = 0;
    while (t < n) { ssize_t r = read(s, (char *)buf + t, n - t); if (r <= 0) return -1; t += (size_t)r; }
    return 0;
}

static void put_u32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
static void put_f64(uint8_t *p, double v)   { memcpy(p, &v, 8); }
static void put_f32(uint8_t *p, float v)    { memcpy(p, &v, 4); }

/* == main_stage3b.c epoch_write_config() == */
static void write_config(int ch, chan_t *st)
{
    uint32_t base = (uint32_t)ch * CH_STRIDE;
    int32_t  cs   = (int32_t)round((st->fd / FS) * 4294967296.0);
    double   fcd  = F_CODE * (1.0 + st->fd / 1.57542e9);
    uint32_t cstep = (uint32_t)round((fcd / FS) * 65536.0);
    uint32_t cphw  = (uint32_t)(st->code_phase * 65536.0);
    wr(base + 0x10, (uint32_t)st->prn);
    wr(base + 0x18, (uint32_t)cs);
    wr(base + 0x20, st->carrier_phase);
    wr(base + 0x28, cphw);
    wr(base + 0x30, cstep);
}

/* == main_stage3b.c epoch_update_channel() == */
static void update_channel(int ch, chan_t *st, float out[6])
{
    uint32_t base = (uint32_t)ch * CH_STRIDE;
    double Ie = rds(base + 0x40), Qe = rds(base + 0x48), Ip = rds(base + 0x50);
    double Qp = rds(base + 0x58), Il = rds(base + 0x60), Ql = rds(base + 0x68);

    /* FIX 1: NCO latches one sample step short of the 4000 the epoch ran -> add it back. */
    st->carrier_phase = rd(base + 0x70) + (uint32_t)(int32_t)round((st->fd / FS) * 4294967296.0);

    /* FIX 2: advance code phase exactly in double precision instead of reading back the Q16.16 NCO. */
    double fcd = F_CODE * (1.0 + st->fd / 1.57542e9);
    st->code_phase = fmod(st->code_phase + (N_1MS * fcd / FS), (double)N_CHIPS);

    double E = sqrt(Ie * Ie + Qe * Qe), L = sqrt(Il * Il + Ql * Ql);
    st->ch_lock++;
    if (st->ch_lock < FLL_EPOCHS) {
        if (st->ch_lock >= 2) {
            double dot = Ip * st->prev_Ip + Qp * st->prev_Qp;
            double cross = Ip * st->prev_Qp - Qp * st->prev_Ip;
            if (dot != 0.0) st->fd -= (B_FLL / 0.25) * (atan(cross / dot) / (2.0 * M_PI));
        }
    } else if (Ip != 0.0) {
        double e = atan(Qp / Ip) / (2.0 * M_PI);
        double W = B_PLL / 0.53;
        st->fd += 1.4 * W * (e - st->err_prev) + W * W * e * T_EPOCH;
        st->err_prev = e;
    }
    if (E + L > 0.0) st->code_phase -= (B_DLL / 0.25) * ((E - L) / (E + L) / 2.0) * T_EPOCH;
    st->prev_Ip = Ip; st->prev_Qp = Qp;

    out[0] = (float)Ip; out[1] = (float)Qp; out[2] = (float)Ie; out[3] = (float)Qe; out[4] = (float)Il; out[5] = (float)Ql;
}

static int run_session(int s)
{
    uint8_t h[16];
    if (read_all(s, h, 16) < 0) return -1;
    uint32_t ver, nsat, nep;
    memcpy(&ver, h + 4, 4); memcpy(&nsat, h + 8, 4); memcpy(&nep, h + 12, 4);
    if (memcmp(h, "GPSM", 4) || ver != 2 || nsat != 4) { fprintf(stderr, "bad header\n"); return -1; }

    chan_t ch[4];
    for (int i = 0; i < 4; i++) {
        uint8_t a[24]; int32_t prn; double fd0, cp0;
        if (read_all(s, a, 24) < 0) return -1;
        memcpy(&prn, a, 4); memcpy(&fd0, a + 8, 8); memcpy(&cp0, a + 16, 8);
        memset(&ch[i], 0, sizeof(chan_t));
        ch[i].prn = prn; ch[i].fd = fd0; ch[i].code_phase = cp0;
        printf("  ch%d PRN %2d fd0 %+9.2f Hz  cp0 %9.4f chips\n", i, prn, fd0, cp0);
    }
    fflush(stdout);

    wr(REG_IRQ_STATUS, 0x7);                      /* reset epoch counter + sticky flags */
    dma[MM2S_DMACR / 4] = 0x1;                    /* MM2S run, once */

    static uint8_t win[32000];
    uint8_t tlm[4 * 48];
    struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
    uint32_t ep;
    for (ep = 0; ep < nep; ep++) {
        if (read_all(s, win, 32000) < 0) { fprintf(stderr, "PC closed at epoch %u\n", ep); return -1; }
        for (int i = 0; i < 4 * N_1MS; i++)
            dma_words[i] = ((uint32_t)win[2 * i + 1] << 8) | (uint32_t)win[2 * i];

        for (int c = 0; c < 4; c++) {
            put_u32(tlm + c * 48 + 0, ep);
            put_u32(tlm + c * 48 + 4, ch[c].carrier_phase);
            put_f64(tlm + c * 48 + 8, ch[c].fd);
            put_f64(tlm + c * 48 + 16, ch[c].code_phase);
            write_config(c, &ch[c]);
        }
        dma[MM2S_SA / 4]     = dma_phys;
        dma[MM2S_LENGTH / 4] = 4 * N_1MS * 4;     /* 64000 bytes */
        wr(0x00, 0x1);                            /* ap_start, all 4 channels */

        int guard = 10000000;
        while (!(dma[MM2S_DMASR / 4] & 0x2)) if (--guard <= 0) { fprintf(stderr, "DMA timeout ep %u\n", ep); return -1; }
        guard = 10000000;
        while (!(rd(0x00) & 0x2)) if (--guard <= 0) { fprintf(stderr, "ap_done timeout ep %u\n", ep); return -1; }

        for (int c = 0; c < 4; c++) {
            float v[6];
            update_channel(c, &ch[c], v);
            for (int k = 0; k < 6; k++) put_f32(tlm + c * 48 + 24 + 4 * k, v[k]);
        }
        size_t sent = 0;
        while (sent < sizeof(tlm)) { ssize_t r = send(s, tlm + sent, sizeof(tlm) - sent, 0); if (r <= 0) return -1; sent += (size_t)r; }
        if ((ep + 1) % 10000 == 0) { printf("  epoch %u / %u\n", ep + 1, nep); fflush(stdout); }
    }
    clock_gettime(CLOCK_MONOTONIC, &t1);
    double dt = (t1.tv_sec - t0.tv_sec) + 1e-9 * (t1.tv_nsec - t0.tv_nsec);
    printf("run complete: %u epochs in %.1f s (%.0f epochs/s); PL epoch counter = %u\n", ep, dt, ep / dt, rd(REG_EPOCH_COUNT));
    fflush(stdout);
    return 0;
}

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    if (argc < 2) { fprintf(stderr, "usage: %s <dma_phys_hex>\n", argv[0]); return 1; }
    init_hw((uint32_t)strtoul(argv[1], NULL, 16));
    int srv = socket(AF_INET, SOCK_STREAM, 0), one = 1;
    setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    struct sockaddr_in a = { .sin_family = AF_INET, .sin_addr.s_addr = INADDR_ANY, .sin_port = htons(PORT) };
    if (bind(srv, (struct sockaddr *)&a, sizeof(a)) < 0 || listen(srv, 1) < 0) { perror("bind/listen"); return 1; }
    printf("ps_server_m4 listening on %d\n", PORT);
    for (;;) {
        int s = accept(srv, NULL, NULL);
        if (s < 0) continue;
        setsockopt(s, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
        printf("client connected\n");
        run_session(s);
        close(s);
    }
}
