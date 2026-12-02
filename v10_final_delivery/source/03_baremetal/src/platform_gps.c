/*
 * platform_gps.c -- lwIP platform layer for the GPS M5 bare-metal server (Zynq-7000, SDT flow).
 *
 * WHY THIS FILE EXISTS
 *   AMD's lwIP templates in the SDT flow (Vitis 2023.2+) drive lwIP's timers from a TTC or AXI timer
 *   interrupt through xiltimer (template platform.c). Neither the PYNQ-Z2 nor the ZedBoard hardware
 *   design enables a TTC, the PL is frozen, so that path is unavailable. (The older platform_zynq.c,
 *   which used the private SCU timer, is compiled only in the non-SDT flow.)
 *   Instead the 50 ms tick is POLLED from the Cortex-A9 global timer (XTime_GetTime, always present)
 *   by platform_poll() in the main loop. The server's main loop never blocks longer than one epoch
 *   (~1.3 ms), so polling is far more frequent than the 50 ms the tick needs.
 *   The Ethernet MAC's own RX/TX interrupts are unchanged (set up by the lwIP adapter, xemac_add()).
 *
 * The tick body (timer_callback) is copied from the template platform.c: same counters, same periods
 * (fast TCP timer 250 ms, slow 500 ms, DHCP fine 500 ms / coarse 60 s, ACD 100 ms).
 */
#include "platform.h"
#include "platform_config.h"
#include "xil_cache.h"
#include "xiltimer.h"      /* SDT flow: XTime / XTime_GetTime / COUNTS_PER_SECOND live here (no xtime_l.h) */
#include "lwip/tcp.h"
#if LWIP_DHCP==1
#include "lwip/dhcp.h"
volatile int dhcp_timoutcntr = 240;           /* 240 ticks x 50 ms = 12 s, as in the template */
void dhcp_fine_tmr();
void dhcp_coarse_tmr();
#endif
#if LWIP_DHCP_DOES_ACD_CHECK
#include "lwip/acd.h"
#endif

volatile int TcpFastTmrFlag = 0;
volatile int TcpSlowTmrFlag = 0;

#define TICK_MS 50
static XTime next_tick;

static void timer_callback(void)               /* == template platform.c timer_callback() */
{
	static int Tcp_Fasttimer = 0, Tcp_Slowtimer = 0;
#if LWIP_DHCP==1
	static int dhcp_timer = 0, dhcp_finetimer = 0;
#if LWIP_DHCP_DOES_ACD_CHECK == 1
	static int acd_timer = 0;
#endif
#endif
	Tcp_Fasttimer++; Tcp_Slowtimer++;
#if LWIP_DHCP==1
	dhcp_finetimer++; dhcp_timer++; dhcp_timoutcntr--;
#if LWIP_DHCP_DOES_ACD_CHECK == 1
	acd_timer++;
#endif
#endif
	if (Tcp_Fasttimer % 5 == 0)  TcpFastTmrFlag = 1;
	if (Tcp_Slowtimer % 10 == 0) TcpSlowTmrFlag = 1;
#if LWIP_DHCP==1
	if (dhcp_finetimer % 10 == 0) dhcp_fine_tmr();
	if (dhcp_timer >= 1200) { dhcp_coarse_tmr(); dhcp_timer = 0; }
#if LWIP_DHCP_DOES_ACD_CHECK == 1
	if (acd_timer % 2 == 0) acd_tmr();
#endif
#endif
}

void platform_poll(void)
{
	XTime now;
	XTime_GetTime(&now);
	while (now >= next_tick) {                   /* catch up if the loop was busy */
		timer_callback();
		next_tick += (XTime)COUNTS_PER_SECOND / (1000 / TICK_MS);
	}
}

void init_platform(void)
{
	/* Caches: the standalone BSP boot code already enables I/D caches on the Cortex-A9. */
	XTime_GetTime(&next_tick);
	next_tick += (XTime)COUNTS_PER_SECOND / (1000 / TICK_MS);
}

void cleanup_platform(void) { Xil_DCacheDisable(); Xil_ICacheDisable(); }

u64 get_time_ms(void)
{
	XTime t;
	XTime_GetTime(&t);
	return (u64)(t / (COUNTS_PER_SECOND / 1000));
}
