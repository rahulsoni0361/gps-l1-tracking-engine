/* platform_config.h -- written by hand (the template generates it from CMake metadata).
 * Both target boards use the Zynq PS Ethernet MAC GEM0 at 0xE000B000 (XPAR_XEMACPS_0_BASEADDR). */
#ifndef __PLATFORM_CONFIG_H_
#define __PLATFORM_CONFIG_H_
#include "xparameters.h"
#ifdef XPAR_XEMACPS_0_BASEADDR
#define PLATFORM_EMAC_BASEADDR XPAR_XEMACPS_0_BASEADDR
#else
#define PLATFORM_EMAC_BASEADDR 0xE000B000
#endif
#endif
