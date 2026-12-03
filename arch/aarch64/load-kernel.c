// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) 2022, Ivaylo Ivanov <ivo.ivanov.ivanov1@gmail.com>
 * Copyright (c) 2026, Igor Belwon <igor.belwon@mentallysanemainliners.org>
 */

#include <main/boot.h>
#include <string.h>

#ifdef CONFIG_SAMSUNG_ON5XELTE
#include <lib/debug.h>

static void on5xelte_check_handoff(void)
{
	unsigned long el, sctlr, frequency;
	__asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
	if (el == 4)
		__asm__ volatile("mrs %0, sctlr_el1" : "=r"(sctlr));
	else if (el == 8)
		__asm__ volatile("mrs %0, sctlr_el2" : "=r"(sctlr));
	else
		goto refuse;
	__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(frequency));
	printk(KERN_INFO, "ARM64 handoff CurrentEL=%x SCTLR=%x CNTFRQ=%x\n",
	       (unsigned int)el, (unsigned int)sctlr, (unsigned int)frequency);
	/* ARM64 boot protocol requires MMU and data cache disabled. */
	if (sctlr & 5)
		goto refuse;
#ifdef CONFIG_SIMPLE_FB
	/* This first kernel DT describes the physically accepted ARGB surface. */
	unsigned int fb = *(volatile unsigned int*)0x14830880;
	unsigned int format = (*(volatile unsigned int*)0x14830050 >> 2) & 31;
	if (fb != 0x67000000 || (format != 0 && format != 4))
		goto refuse;
#endif
	return;
refuse:
	printk(KERN_ERR, "ON5XELTE handoff contract differs; refusing kernel jump\n");
	for (;;)
		__asm__ volatile("wfe");
}
#endif

void arch_load_kernel(void* kernel, void* dt, void* ramdisk)
{
#ifdef CONFIG_SAMSUNG_ON5XELTE
	on5xelte_check_handoff();
#endif
	memcpy((void*)CONFIG_PAYLOAD_ENTRY, kernel, (unsigned long) &kernel_size);
#ifndef CONFIG_RAMDISK_NO_COPY
	__optimized_memcpy((void*)CONFIG_RAMDISK_ENTRY, ramdisk, (unsigned long) &ramdisk_size);
#endif
#ifdef CONFIG_SAMSUNG_ON5XELTE
	/* Newly copied instructions must be visible before the final branch. */
	__asm__ volatile("dsb sy\nic iallu\ndsb sy\nisb" ::: "memory");
#endif
	load_kernel_and_jump(dt, 0, 0, 0, (void*)CONFIG_PAYLOAD_ENTRY);
}
