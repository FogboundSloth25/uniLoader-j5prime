// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) 2022, Ivaylo Ivanov <ivo.ivanov.ivanov1@gmail.com>
 * Copyright (c) 2026, Igor Belwon <igor.belwon@mentallysanemainliners.org>
 */

#include <main/boot.h>
#include <string.h>
#include <drivers/ramdisk-handler.h>
#include <main/boot-timing.h>
#ifdef CONFIG_ARM64_INITRD_IN_PLACE
#include <main/initrd-layout.h>
#include <lib/libfdt/libfdt.h>
#endif

#ifdef CONFIG_ARM64_HANDOFF_CACHE
#include <lib/debug.h>

extern void arm64_dcache_disable(void);
extern void arm64_clean_range_poc(unsigned long start, unsigned long end);
#ifdef CONFIG_ARM64_HANDOFF_TRACE
extern void arm64_trace_prepare(void *kernel, void *dt, void *ramdisk);
#endif

static unsigned long handoff_sctlr(void)
{
	unsigned long el, sctlr;
	__asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
	if (el == 8)
		__asm__ volatile("mrs %0, sctlr_el2" : "=r"(sctlr));
	else
		__asm__ volatile("mrs %0, sctlr_el1" : "=r"(sctlr));
	return sctlr;
}

static void arm64_check_handoff(void)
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
	/* Keep the MMU-off requirement. C=1 is prepared, not rejected. */
	if (sctlr & 1)
		goto refuse;
#ifdef CONFIG_ARM64_HANDOFF_TEST_REFUSAL
	/* Same failing predicate as phone revision 47e6427; rig only. */
	if (sctlr & 4) {
		printk(KERN_ERR, "LEGACY GUARD: refusing cache-on kernel jump\n");
		goto refuse;
	}
#endif
#if defined(CONFIG_SAMSUNG_ON5XELTE) && defined(CONFIG_SIMPLE_FB)
	/* This first kernel DT describes the physically accepted ARGB surface. */
	unsigned int fb = *(volatile unsigned int*)0x14830880;
	unsigned int format = (*(volatile unsigned int*)0x14830050 >> 2) & 31;
	if (fb != 0x67000000 || (format != 0 && format != 4))
		goto refuse;
#endif
	return;
refuse:
	printk(KERN_ERR, "ARM64 handoff contract differs; refusing kernel jump\n");
	for (;;)
		__asm__ volatile("wfe");
}
#endif

void arch_load_kernel(void* kernel, void* dt, void* ramdisk)
{
#ifdef CONFIG_ARM64_HANDOFF_TEST_DCACHE
	/* QEMU fixture: mirror the observed M=0,C=1, not phone MMIO. */
	unsigned long fixture_el, fixture_sctlr;
	__asm__ volatile("mrs %0, CurrentEL" : "=r"(fixture_el));
	fixture_sctlr = handoff_sctlr();
	if (fixture_sctlr & 1)
		for (;;)
			__asm__ volatile("wfe");
	fixture_sctlr |= 4;
	if (fixture_el == 8)
		__asm__ volatile("msr sctlr_el2, %0\nisb" :: "r"(fixture_sctlr) : "memory");
	else
		__asm__ volatile("msr sctlr_el1, %0\nisb" :: "r"(fixture_sctlr) : "memory");
	printk(KERN_INFO, "QEMU FIXTURE: SCTLR.C=1 with MMU off\n");
#endif
#ifdef CONFIG_ARM64_HANDOFF_CACHE
	arm64_check_handoff();
#endif
#ifdef CONFIG_ARM64_INITRD_IN_PLACE
	if (!retained_initrd_safe(dt, kernel, (unsigned long)&kernel_size,
	        (unsigned long)ramdisk, (unsigned long)&ramdisk_size)) {
		printk(KERN_ERR, "Unsafe retained initrd; refusing kernel jump\n");
		for (;;) __asm__ volatile("wfe");
	}
#endif
	memcpy((void*)CONFIG_PAYLOAD_ENTRY, kernel, (unsigned long) &kernel_size);
#if !defined(CONFIG_RAMDISK_NO_COPY) && !defined(CONFIG_ARM64_INITRD_IN_PLACE)
	__optimized_memcpy((void*)CONFIG_RAMDISK_ENTRY, ramdisk, (unsigned long) &ramdisk_size);
#endif
	boot_timing_mark(3);
#ifdef CONFIG_ARM64_HANDOFF_CACHE
	arm64_dcache_disable();
	arm64_clean_range_poc(CONFIG_PAYLOAD_ENTRY,
		CONFIG_PAYLOAD_ENTRY + (unsigned long)&kernel_size);
	arm64_clean_range_poc(ramdisk_handler_address(),
		ramdisk_handler_address() + (unsigned long)&ramdisk_size);
	boot_timing_mark(4);
	if (boot_timing_publish(dt)) {
		printk(KERN_ERR, "Boot timing publication failed; refusing jump\n");
		for (;;) __asm__ volatile("wfe");
	}
	arm64_clean_range_poc((unsigned long)dt,
		(unsigned long)dt + CONFIG_FDT_BUF_SIZE);
	/* No new dirty data is allocated after cache disable. */
	__asm__ volatile("dsb sy\nic iallu\ndsb sy\nisb" ::: "memory");
	unsigned long ready = handoff_sctlr();
	if (ready & 5) {
		printk(KERN_ERR, "ARM64 cache preparation failed; refusing jump\n");
		for (;;)
			__asm__ volatile("wfe");
	}
	printk(KERN_INFO, "ARM64 CACHE READY: MMU=0 D-cache=0 PoC cleaned\n");
#endif
#ifdef CONFIG_ARM64_HANDOFF_TRACE
	arm64_trace_prepare(kernel, dt, ramdisk);
#endif
	load_kernel_and_jump(dt, 0, 0, 0, (void*)CONFIG_PAYLOAD_ENTRY);
}
