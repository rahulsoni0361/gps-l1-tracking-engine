/*
 * main.c -- GPS L1 C/A tracker, Milestone 5 bare-metal Ethernet server (Zynq-7000, lwIP 2.2 RAW API).
 *
 * Structure follows AMD's lwip_tcp_perf_server/src/main.c (lwip_init, xemac_add, DHCP with a 12 s
 * timeout and fallback to a static address, then a polling main loop); the timer is polled instead of
 * interrupt-driven (see platform_gps.c), and the TCP application is gps_server.c.
 *
 * Network: DHCP first. If no DHCP server answers within ~12 s the board uses 192.168.1.10/24, gw .1.
 * The address in use is printed on the UART (115200 8N1). Change DEFAULT_* below for another subnet.
 * MAC: 00:0a:35:00:01:02 (AMD example default) -- fine for one board per LAN; change the last byte if two.
 */
#include <stdio.h>
#include "xparameters.h"
#include "xil_printf.h"
#include "netif/xadapter.h"
#include "lwip/init.h"
#include "lwip/inet.h"
#include "lwip/priv/tcp_priv.h"
#include "platform.h"
#include "platform_config.h"
#include "gps_server.h"
#if LWIP_DHCP==1
#include "lwip/dhcp.h"
extern volatile int dhcp_timoutcntr;
#endif

#define DEFAULT_IP_ADDRESS "192.168.1.10"
#define DEFAULT_IP_MASK    "255.255.255.0"
#define DEFAULT_GW_ADDRESS "192.168.1.1"

extern volatile int TcpFastTmrFlag;
extern volatile int TcpSlowTmrFlag;
struct netif server_netif;

static void print_ip(const char *msg, ip_addr_t *ip)
{
	xil_printf("%s%d.%d.%d.%d\r\n", msg, ip4_addr1(ip), ip4_addr2(ip), ip4_addr3(ip), ip4_addr4(ip));
}

static void assign_default_ip(ip_addr_t *ip, ip_addr_t *mask, ip_addr_t *gw)
{
	xil_printf("Configuring default IP %s\r\n", DEFAULT_IP_ADDRESS);
	inet_aton(DEFAULT_IP_ADDRESS, ip);
	inet_aton(DEFAULT_IP_MASK, mask);
	inet_aton(DEFAULT_GW_ADDRESS, gw);
}

int main(void)
{
	struct netif *netif = &server_netif;
	unsigned char mac[] = { 0x00, 0x0a, 0x35, 0x00, 0x01, 0x02 };

	init_platform();
	xil_printf("\r\n\r\n----- GPS L1 C/A tracker, Milestone 5 bare-metal Ethernet server (lwIP RAW) -----\r\n");

	lwip_init();
	if (!xemac_add(netif, NULL, NULL, NULL, mac, PLATFORM_EMAC_BASEADDR)) {
		xil_printf("Error adding network interface\r\n");
		return -1;
	}
	netif_set_default(netif);
	netif_set_up(netif);

#if LWIP_DHCP==1
	dhcp_start(netif);
	dhcp_timoutcntr = 240;
	while ((netif->ip_addr.addr == 0) && (dhcp_timoutcntr > 0)) {
		xemacif_input(netif);
		platform_poll();                 /* drives dhcp_timoutcntr and the DHCP timers */
	}
	if (netif->ip_addr.addr == 0) {
		xil_printf("DHCP timed out\r\n");
		dhcp_stop(netif);
		assign_default_ip(&netif->ip_addr, &netif->netmask, &netif->gw);
	}
#else
	assign_default_ip(&netif->ip_addr, &netif->netmask, &netif->gw);
#endif
	xil_printf("MAC     : %02x:%02x:%02x:%02x:%02x:%02x (fixed; a router reservation keeps the IP stable)\r\n",
	           mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
	print_ip("Board IP: ", &netif->ip_addr);
	print_ip("Netmask : ", &netif->netmask);
	print_ip("Gateway : ", &netif->gw);

	print_app_header();
	start_application();

	while (1) {
		platform_poll();
		if (TcpFastTmrFlag) { tcp_fasttmr(); TcpFastTmrFlag = 0; }
		if (TcpSlowTmrFlag) { tcp_slowtmr(); TcpSlowTmrFlag = 0; }
		xemacif_input(netif);
		gps_poll();                          /* run any complete epochs outside lwIP callbacks */
	}
	return 0;
}
