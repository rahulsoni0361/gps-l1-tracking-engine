/*
 * gps_server.c -- Milestone 5 bare-metal PS server: PC -> ZedBoard/PYNQ-Z2 -> PC over Ethernet.
 *
 * Standalone (no OS) + lwIP 2.2 RAW API. This is the bare-metal twin of ps_server_m4.c (the embedded
 * Linux server validated on the PYNQ-Z2): SAME wire protocol byte for byte, SAME per-epoch register
 * sequence, SAME loop maths (copied from main_stage3b.c epoch_write_config()/epoch_update_channel(),
 * including FIX 1 and FIX 2). Only the transport and the memory access change:
 *   Linux:      /dev/mem mmap + CMA buffer + blocking sockets
 *   bare-metal: Xil_In32/Xil_Out32 + static DDR buffer + Xil_DCacheFlushRange + lwIP RAW callbacks
 * The PC side (pc/m4_client.py) is unchanged; only --host differs.
 * In this package: ps_server_m4.c is source/05_board_linux/; main_stage3b.c is the M3/M4 SD-card
 * bare-metal app delivered earlier (same loop code); track.py (pc/) is the floating-point reference
 * these loops are checked against every epoch by pc/run_test.py.
 *
 * WIRE FORMAT (little endian, no padding) -- identical to ps_server_m4.c:
 *   PC -> board  header   : "GPSM", u32 version(=2), u32 n_sats(=4), u32 n_epochs                  16 B
 *   PC -> board  per sat  : i32 prn, i32 pad, f64 fd0 (Hz), f64 cp0 (chips at window sample 0)     24 B x 4
 *   PC -> board  per epoch: 4 windows x 4000 samples x (int8 I, int8 Q), channel-major           32000 B
 *   board -> PC  per epoch: 4 x telemetry, channel order                                          48 B x 4
 *     telemetry: u32 ep, u32 carrier_phase0, f64 fd_used, f64 cp_used, f32 Ip,Qp,Ie,Qe,Il,Ql
 *
 * DESIGN NOTES (why it is written this way)
 *   - PL work runs in gps_poll() from the main loop, never inside tcp_recv: an epoch takes ~1 ms of
 *     busy-waiting on the PL, and lwIP callbacks must return quickly.
 *   - Flow control: tcp_recved() is called only for bytes actually consumed by an epoch, so the PC can
 *     never have more than one TCP window (64 KB) in flight beyond what has been processed. The receive
 *     buffer is sized to hold that window plus one epoch, so the copy in the callback never fails.
 *   - Nagle is disabled: the PC waits for each 192 B telemetry block before sending the next epoch
 *     (lock-step), so a delayed small segment would stall the whole run.
 *   - No %f anywhere: Vitis links newlib-nano, which has no float printf (see main_stage3b.c v2.2).
 *   - One session per connection, then the board closes and waits for the next run, like Linux.
 */
#include <stdio.h>
#include <string.h>
#include <math.h>
#include <stdint.h>
#include "gps_server.h"
#include "xil_io.h"
#include "xil_cache.h"
#include "xparameters.h"

/* ---- hardware (same addresses as main_stage3b.c, both boards) ----
 * PL register map (gps_tracker_config_s_axi.vhd). Channel c (0..3) uses base c*0x100, i.e. address
 * bits 9:8 select the channel. Offsets inside a channel block:
 *   0x00  control (ch 0 block only): write 1 = ap_start for all 4 channels; read bit1 = ap_done
 *   0x10  PRN (1..31; PRN 32 is not addressable by the 5-bit code ROM index)
 *   0x18  carrier NCO step, signed 32-bit  = round(fd/FS * 2^32)
 *   0x20  carrier NCO start phase, 32-bit  (fraction of a cycle * 2^32)
 *   0x28  code NCO start phase, Q16.16 chips
 *   0x30  code NCO step,  Q16.16 chips per sample = fcode_doppler/FS * 2^16
 *   0x40..0x68  correlator outputs Ie,Qe,Ip,Qp,Il,Ql (signed 32-bit, scaled by CORR_DIV below)
 *   0x70  carrier NCO phase latched at end of epoch
 *   0x80  sticky IRQ status (write 1 to clear; bit0 epoch, bit1 done, bit2 resets the epoch counter)
 *   0x84  epoch counter (16 bits)
 * AXI DMA (MM2S only) at 0x40400000 feeds the four channels' samples into the PL AXI-Stream. */
#define CONFIG_BASE     0x40000000u
#define DMA_BASE        0x40400000u
#define CH_STRIDE       0x100
#define REG_IRQ_STATUS  0x80
#define REG_EPOCH_COUNT 0x84
#define MM2S_DMACR  0x00
#define MM2S_DMASR  0x04
#define MM2S_SA     0x18
#define MM2S_LENGTH 0x28

/* ---- tracking constants (== ps_server_m4.c == main_stage3b.c == track.py) ---- */
#define F_CODE   1.023e6
#define FS       4.0e6
#define N_CHIPS  1023
#define N_1MS    4000
#define B_FLL      5.0
#define B_PLL      15.0
#define B_DLL      1.0
#define FLL_EPOCHS 50
#define T_EPOCH    1.0e-3
#define CORR_DIV   131072000.0    /* PL accumulator full scale -> |P| ~0.3-0.5 when locked, ~0.04 noise */
#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define EPOCH_IN   32000          /* bytes per epoch from the PC   */
#define TLM_OUT    (4 * 48)       /* bytes per epoch to the PC     */
#define RX_CAP     (128 * 1024)   /* >= TCP_WND (65535) + one epoch */

typedef struct { double code_phase, fd; uint32_t carrier_phase; double prev_Ip, prev_Qp, err_prev; int ch_lock; int prn; } chan_t;
enum { ST_IDLE, ST_HDR, ST_SATS, ST_RUN };

static struct tcp_pcb *c_pcb;
static int      state = ST_IDLE;
static uint8_t  rxbuf[RX_CAP];
static uint32_t rx_rd, rx_wr;                 /* valid data = rxbuf[rx_rd .. rx_wr) */
static int      peer_closed;
static chan_t   ch[4];
static uint32_t n_ep, ep;
static u64      t_start;
static uint32_t dma_words[4 * N_1MS] __attribute__((aligned(32)));   /* 64000 B, DDR, phys == virt */

static inline void     wr(uint32_t off, uint32_t v) { Xil_Out32(CONFIG_BASE + off, v); }
static inline uint32_t rd(uint32_t off)             { return Xil_In32(CONFIG_BASE + off); }
static inline double   rds(uint32_t off)            { return (double)(int32_t)rd(off) / CORR_DIV; }
static inline void     dwr(uint32_t off, uint32_t v) { Xil_Out32(DMA_BASE + off, v); }
static inline uint32_t drd(uint32_t off)             { return Xil_In32(DMA_BASE + off); }
static void put_u32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
static void put_f64(uint8_t *p, double v)   { memcpy(p, &v, 8); }
static void put_f32(uint8_t *p, float v)    { memcpy(p, &v, 4); }

/* == ps_server_m4.c write_config() == main_stage3b.c epoch_write_config() == */
static void write_config(int c, chan_t *st)
{
    uint32_t base = (uint32_t)c * CH_STRIDE;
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

/* == ps_server_m4.c update_channel() == main_stage3b.c epoch_update_channel() == */
static void update_channel(int c, chan_t *st, float out[6])
{
    uint32_t base = (uint32_t)c * CH_STRIDE;
    double Ie = rds(base + 0x40), Qe = rds(base + 0x48), Ip = rds(base + 0x50);
    double Qp = rds(base + 0x58), Il = rds(base + 0x60), Ql = rds(base + 0x68);

    /* FIX 1: NCO latches one sample step short of the 4000 the epoch ran -> add it back. */
    st->carrier_phase = rd(base + 0x70) + (uint32_t)(int32_t)round((st->fd / FS) * 4294967296.0);

    /* FIX 2: advance code phase exactly in double precision instead of reading back the Q16.16 NCO. */
    double fcd = F_CODE * (1.0 + st->fd / 1.57542e9);
    st->code_phase = fmod(st->code_phase + (N_1MS * fcd / FS), (double)N_CHIPS);

    /* Loops (1 ms update, all in the PS):
     *   epochs 1..49 : FLL, cross/dot frequency discriminator, B_FLL 5 Hz -- pulls in the acquisition
     *                  Doppler error (up to ~+-250 Hz from the coarse 2-D search);
     *   epoch 50 on  : Costas PLL, atan(Q/I) (insensitive to the 180 deg nav-bit flips), 2nd order,
     *                  B_PLL 15 Hz, natural frequency W = B/0.53, damping ~0.7 (the 1.4*W term);
     *   every epoch  : DLL, normalised early-minus-late envelope (E-L)/(E+L), B_DLL 1 Hz, half-chip spacing.
     *                  Sign: E > L means the replica is late -> code_phase decreases. */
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

/* One epoch: identical sequence to ps_server_m4.c run_session() loop body. Returns 0 on success. */
static int run_epoch(const uint8_t *win, uint8_t *tlm)
{
    /* Pack each int8 I/Q pair into one 32-bit DMA word: bits 7:0 = I, bits 15:8 = Q, 31:16 unused.
     * Order = channel 0's 4000 samples, then channel 1's, ... (the PL splits the 16000-word burst). */
    for (int i = 0; i < 4 * N_1MS; i++)
        dma_words[i] = ((uint32_t)win[2 * i + 1] << 8) | (uint32_t)win[2 * i];

    for (int c = 0; c < 4; c++) {
        put_u32(tlm + c * 48 + 0, ep);
        put_u32(tlm + c * 48 + 4, ch[c].carrier_phase);
        put_f64(tlm + c * 48 + 8, ch[c].fd);
        put_f64(tlm + c * 48 + 16, ch[c].code_phase);
        write_config(c, &ch[c]);
    }
    /* DMA must run concurrently with ap_start (PL drains AXIS while armed) -- main_stage3b.c. */
    Xil_DCacheFlushRange((UINTPTR)dma_words, sizeof(dma_words));
    dwr(MM2S_SA, (uint32_t)(UINTPTR)dma_words);
    dwr(MM2S_LENGTH, 4 * N_1MS * 4);              /* 64000 bytes */
    wr(0x00, 0x1);                                /* ap_start, all 4 channels */

    int guard = 10000000;
    while (!(drd(MM2S_DMASR) & 0x2)) if (--guard <= 0) { xil_printf("DMA timeout ep %d\r\n", (int)ep); return -1; }
    guard = 10000000;
    while (!(rd(0x00) & 0x2)) if (--guard <= 0) { xil_printf("ap_done timeout ep %d\r\n", (int)ep); return -1; }

    for (int c = 0; c < 4; c++) {
        float v[6];
        update_channel(c, &ch[c], v);
        for (int k = 0; k < 6; k++) put_f32(tlm + c * 48 + 24 + 4 * k, v[k]);
    }
    return 0;
}

/* ---------------- TCP glue (lwIP RAW API) ---------------- */
static void session_reset(void) { state = ST_IDLE; rx_rd = rx_wr = 0; peer_closed = 0; c_pcb = NULL; }

static void session_close(const char *why)
{
    xil_printf("session closed: %s (epochs done %d of %d)\r\n", why, (int)ep, (int)n_ep);
    if (c_pcb) {
        tcp_arg(c_pcb, NULL); tcp_recv(c_pcb, NULL); tcp_err(c_pcb, NULL);
        if (tcp_close(c_pcb) != ERR_OK) tcp_abort(c_pcb);
    }
    session_reset();
}

static void on_err(void *arg, err_t err)
{
    (void)arg;
    xil_printf("connection error %d (pcb already freed by lwIP)\r\n", (int)err);
    c_pcb = NULL;                       /* lwIP frees the pcb before calling this */
    session_reset();
}

static err_t on_recv(void *arg, struct tcp_pcb *tpcb, struct pbuf *p, err_t err)
{
    (void)arg; (void)tpcb; (void)err;
    if (p == NULL) { peer_closed = 1; return ERR_OK; }
    if (rx_rd > 0 && rx_wr + p->tot_len > RX_CAP) {          /* compact */
        memmove(rxbuf, rxbuf + rx_rd, rx_wr - rx_rd);
        rx_wr -= rx_rd; rx_rd = 0;
    }
    if (rx_wr + p->tot_len > RX_CAP) return ERR_MEM;           /* lwIP keeps p and retries later */
    pbuf_copy_partial(p, rxbuf + rx_wr, p->tot_len, 0);
    rx_wr += p->tot_len;
    pbuf_free(p);                                              /* ACK (tcp_recved) only when consumed */
    return ERR_OK;
}

static void consume(uint32_t n)
{
    rx_rd += n;
    while (n > 0) { u16_t k = (n > 0xFFFF) ? 0xFFFF : (u16_t)n; tcp_recved(c_pcb, k); n -= k; }
    if (rx_rd == rx_wr) rx_rd = rx_wr = 0;
}

static err_t on_accept(void *arg, struct tcp_pcb *newpcb, err_t err)
{
    (void)arg;
    if (err != ERR_OK || newpcb == NULL) return ERR_VAL;
    if (c_pcb != NULL) { tcp_abort(newpcb); return ERR_ABRT; }  /* one client at a time */
    session_reset();
    c_pcb = newpcb;
    tcp_nagle_disable(c_pcb);
    tcp_arg(c_pcb, NULL);
    tcp_recv(c_pcb, on_recv);
    tcp_err(c_pcb, on_err);
    state = ST_HDR;
    xil_printf("client connected\r\n");
    return ERR_OK;
}

void gps_poll(void)
{
    static uint8_t tlm[TLM_OUT];
    if (state == ST_IDLE || c_pcb == NULL) return;

    for (;;) {
        uint32_t avail = rx_wr - rx_rd;
        if (state == ST_HDR) {
            if (avail < 16) break;
            const uint8_t *h = rxbuf + rx_rd;
            uint32_t ver, nsat;
            memcpy(&ver, h + 4, 4); memcpy(&nsat, h + 8, 4); memcpy(&n_ep, h + 12, 4);
            if (memcmp(h, "GPSM", 4) || ver != 2 || nsat != 4) { session_close("bad header"); return; }
            consume(16);
            state = ST_SATS;
        } else if (state == ST_SATS) {
            if (avail < 96) break;
            for (int i = 0; i < 4; i++) {
                const uint8_t *a = rxbuf + rx_rd + 24 * i;
                int32_t prn; double fd0, cp0;
                memcpy(&prn, a, 4); memcpy(&fd0, a + 8, 8); memcpy(&cp0, a + 16, 8);
                memset(&ch[i], 0, sizeof(chan_t));
                ch[i].prn = prn; ch[i].fd = fd0; ch[i].code_phase = cp0;
                xil_printf("  ch%d PRN %2d fd0 %d Hz  cp0 %d mchip\r\n", i, (int)prn, (int)fd0, (int)(cp0 * 1000.0));
            }
            consume(96);
            wr(REG_IRQ_STATUS, 0x7);              /* reset epoch counter + sticky flags */
            dwr(MM2S_DMACR, 0x1);                 /* MM2S run, once */
            ep = 0; t_start = get_time_ms();
            xil_printf("run: %d epochs\r\n", (int)n_ep);
            state = ST_RUN;
        } else {                                   /* ST_RUN */
            if (ep >= n_ep) {
                u64 dt = get_time_ms() - t_start;
                xil_printf("run complete: %d epochs in %d ms; PL epoch counter = %d\r\n",
                           (int)ep, (int)dt, (int)(rd(REG_EPOCH_COUNT) & 0xFFFF));
                tcp_output(c_pcb);
                session_close("run complete");
                return;
            }
            if (avail < EPOCH_IN || tcp_sndbuf(c_pcb) < TLM_OUT) break;
            if (run_epoch(rxbuf + rx_rd, tlm) != 0) { session_close("PL timeout"); return; }
            if (tcp_write(c_pcb, tlm, TLM_OUT, TCP_WRITE_FLAG_COPY) != ERR_OK) { session_close("tcp_write"); return; }
            tcp_output(c_pcb);
            consume(EPOCH_IN);
            ep++;
            if (ep % 10000 == 0) xil_printf("  epoch %d / %d\r\n", (int)ep, (int)n_ep);
        }
    }
    if (peer_closed) session_close("PC closed");
}

/* ---------------- Discovery (UDP 8081) ----------------
 * The board's IP comes from DHCP (or the 192.168.1.10 fallback), so the PC cannot know it in advance.
 * The PC broadcasts "GPSM?" to UDP port 8081; the board answers "GPSM-BOARD <ip> 8080" both to the
 * sender (unicast) and as a broadcast, so the answer arrives even if the PC is on another subnet. */
#include "lwip/udp.h"
extern struct netif server_netif;
static void disc_recv(void *arg, struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *addr, u16_t port)
{
    (void)arg;
    if (p == NULL) return;
    if (p->tot_len >= 5 && pbuf_memcmp(p, 0, "GPSM?", 5) == 0) {
        char msg[64];
        int n = snprintf(msg, sizeof msg, "GPSM-BOARD %s %d", ip4addr_ntoa(netif_ip4_addr(&server_netif)), GPS_TCP_PORT);
        for (int k = 0; k < 2; k++) {
            struct pbuf *q = pbuf_alloc(PBUF_TRANSPORT, (u16_t)n, PBUF_RAM);
            if (!q) break;
            memcpy(q->payload, msg, (size_t)n);
            udp_sendto(pcb, q, k == 0 ? addr : IP_ADDR_BROADCAST, port);
            pbuf_free(q);
        }
    }
    pbuf_free(p);
}

static void start_discovery(void)
{
    struct udp_pcb *u = udp_new_ip_type(IPADDR_TYPE_ANY);
    if (!u) { xil_printf("discovery: udp_new failed\r\n"); return; }
    ip_set_option(u, SOF_BROADCAST);
    if (udp_bind(u, IP_ANY_TYPE, GPS_DISC_PORT) != ERR_OK) { xil_printf("discovery: bind failed\r\n"); udp_remove(u); return; }
    udp_recv(u, disc_recv, NULL);
}

void print_app_header(void)
{
    xil_printf("GPS L1 tracker (bare-metal, lwIP) -- GPSM v2 server on TCP port %d, discovery on UDP %d\r\n",
               GPS_TCP_PORT, GPS_DISC_PORT);
    xil_printf("PC: python run_test.py   (finds the board automatically)\r\n");
}

void start_application(void)
{
    start_discovery();
    session_reset();
    struct tcp_pcb *pcb = tcp_new_ip_type(IPADDR_TYPE_ANY);
    if (!pcb) { xil_printf("tcp_new failed\r\n"); return; }
    if (tcp_bind(pcb, IP_ADDR_ANY, GPS_TCP_PORT) != ERR_OK) { xil_printf("bind %d failed\r\n", GPS_TCP_PORT); tcp_close(pcb); return; }
    struct tcp_pcb *lpcb = tcp_listen_with_backlog(pcb, 1);
    if (!lpcb) { xil_printf("listen failed\r\n"); tcp_close(pcb); return; }
    tcp_accept(lpcb, on_accept);
}
