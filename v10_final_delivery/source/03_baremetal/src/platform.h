/* platform.h -- GPS M5 bare-metal platform layer (see platform_gps.c). */
#ifndef __PLATFORM_H_
#define __PLATFORM_H_
#include "xil_types.h"

void init_platform(void);
void cleanup_platform(void);
void platform_poll(void);     /* call from every busy-wait/main loop: drives lwIP's 50 ms tick */
u64 get_time_ms(void);

#endif
