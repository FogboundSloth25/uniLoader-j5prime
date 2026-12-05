/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Copyright (c) 2025, Igor Belwon <igor.belwon@mentallysanemainliners.org>
 */

#include <board.h>
#include <drivers/framework.h>
#include <lib/simplefb.h>

#ifdef CONFIG_EARLYCON
volatile unsigned int* uart = (unsigned int*)0x9000000;

void uart_putc(char ch)
{
	*uart = ch;
}

void uart_puts(const char *s)
{
	while (*s != '\0') 
	{
		uart_putc(*s);
		s++;
	}
}
#endif

#ifdef CONFIG_CENTERED_SPLASH
/* Explicit RAM surface for the service CI fixture, not Samsung hardware. */
static struct video_info service_fb = {
	.format = FB_FORMAT_ARGB8888, .width = 720, .height = 1280,
	.stride = 4, .address = (void *)0x67000000,
};
static const struct device service_devices[] = {
	{ "simplefb", &service_fb, "service-ci-ram-fb" },
};
#endif

struct board_data board_ops = {
	.name = "qemu-virt",
	.quirks = 0,
#ifdef CONFIG_CENTERED_SPLASH
	.devices = service_devices,
	.num_devices = sizeof(service_devices) / sizeof(service_devices[0]),
#endif
};
