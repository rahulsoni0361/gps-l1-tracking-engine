/*
 * gps_server.h -- bare-metal (standalone + lwIP RAW API) twin of ps_server_m4.c.
 * See gps_server.c for the wire format and design notes.
 */
#ifndef GPS_SERVER_H
#define GPS_SERVER_H

#include "lwipopts.h"
#include "lwip/ip_addr.h"
#include "lwip/err.h"
#include "lwip/tcp.h"
#include "lwip/inet.h"
#include "xil_printf.h"
#include "platform.h"

#define GPS_TCP_PORT  8080
#define GPS_DISC_PORT 8081   /* UDP discovery: PC broadcasts "GPSM?", board replies "GPSM-BOARD <ip> 8080" */

void print_app_header(void);
void start_application(void);
/* Called from the main loop after xemacif_input(): runs as many complete epochs as
 * the receive buffer holds. All PL work happens here, never inside an lwIP callback. */
void gps_poll(void);

#endif
