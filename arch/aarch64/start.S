/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Copyright (c) 2022, Ivaylo Ivanov <ivo.ivanov.ivanov1@gmail.com>
 */
#include "asmdefs.h"

#ifdef CONFIG_LINUX_KRNL_HEADER_IMG
#include "linux-kernel-image-header.h"
#endif

.section .text

#if defined(CONFIG_LINUX_KRNL_HEADER_IMG) && !defined(CONFIG_POSITION_INDEPENDENT)
_head:
	linux_image_header _start

_stack_base:
	.quad 0x0

_stack_size:
	.quad _stack_end

.align 4
#endif
ENTRY(_start)
#ifdef CONFIG_ARM64_BOOT_TIMING
#ifndef CONFIG_POSITION_INDEPENDENT
	isb
	mrs x21, cntvct_el0
	adr x23, _image_start
#endif
	isb
	mrs x22, cntvct_el0
#endif
	/* Set up the base address for the stack */
	adrp    x0, _stack_end      /* Load page of the _stack_end symbol */
	add     x0, x0, #:lo12:_stack_end  /* Add the offset within the page */

	/* Set up the stack pointer (SP) */
	mov sp, x0

	/* Zero BSS section */
	adrp    x0, __bss_start
	add     x0, x0, #:lo12:__bss_start
	adrp    x1, __bss_end
	add     x1, x1, #:lo12:__bss_end
1:
	cmp     x0, x1
	b.ge    2f
	str     xzr, [x0], #8
	b       1b
2:

	/* Enable FPU */
	mrs x0, cpacr_el1
	orr x0, x0, #(3 << 20)
	msr cpacr_el1, x0
	isb

#ifdef CONFIG_ARM64_BOOT_TIMING
	adrp x9, validloader_boot_ticks
	add x9, x9, #:lo12:validloader_boot_ticks
	stp x21, x22, [x9]
	adrp x9, validloader_incoming_base
	add x9, x9, #:lo12:validloader_incoming_base
	str x23, [x9]
#endif
	/* Fall through */
#ifdef CONFIG_EMBED_LINUX
	adrp    x0, dtb             /* Load page of dtb */
	add     x0, x0, #:lo12:dtb  /* Add offset within the page */
	adrp    x1, kernel          /* Load page of kernel */
	add     x1, x1, #:lo12:kernel /* Add offset within the page */
#ifndef CONFIG_RAMDISK_NO_COPY
#ifdef CONFIG_ARM64_INITRD_IN_PLACE
#ifdef CONFIG_POSITION_INDEPENDENT
	mov x2, x20
#else
	adrp x2, ramdisk
	add x2, x2, #:lo12:ramdisk
#endif
#else
	adrp    x2, ramdisk          /* Load page of kernel */
	add     x2, x2, #:lo12:ramdisk /* Add offset within the page */
#endif
#endif
#else
	mov x0, xzr
	mov x1, xzr
	mov x2, xzr
#endif

	bl main
END(_start)

ENTRY(load_kernel_and_jump)
	br	x4
END(load_kernel_and_jump)

