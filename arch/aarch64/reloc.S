/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Copyright (c) 2025, Ivaylo Ivanov <ivo.ivanov.ivanov1@gmail.com>
 */
#include "asmdefs.h"

#ifdef CONFIG_LINUX_KRNL_HEADER_IMG
#include "linux-kernel-image-header.h"
#endif

.extern _reloc_size
.extern _start

ENTRY_ALIAS(_head)
#ifdef CONFIG_LINUX_KRNL_HEADER_IMG
	linux_image_header _reloc_entry
#else
	adr	x1, _relocated_uni
	b	 _reloc_entry
#endif

ENTRY_ALIAS(_rel_stack_base)
	.quad _start

ENTRY_ALIAS(_rel_stack_size)
	.quad _reloc_size

ENTRY_ALIAS( _reloc_entry)
#ifdef CONFIG_ARM64_BOOT_TIMING
	isb
	mrs x21, cntvct_el0
	adr x23, _head
#endif
#ifdef CONFIG_ARM64_INITRD_IN_PLACE
	/* ADRP follows the incoming PC, unlike the absolute relocation literals. */
	adrp x20, ramdisk
	add x20, x20, #:lo12:ramdisk
#endif
	adr	x4, _start
	ldr	x5, _rel_stack_base
	cmp	x4, x5
	beq	_entry
#ifdef CONFIG_ARM64_INITRD_IN_PLACE
	/* The legacy forward mover never supported overlapping source/dest.
	 * Refuse it explicitly before retaining any source pages. */
	ldr x6, _rel_stack_size
	add x7, x4, x6
	cmp x7, x5
	b.ls 1f
	add x7, x5, x6
	cmp x7, x4
	b.hi _dead
1:
	/* Copy prefix, retain complete initrd pages, then copy the tail/data.
	 * The final partial initrd page is copied too: no adjacent rodata is lost. */
	ldr x6, _fast_prefix
	cbz x6, 3f
2:
	ldp x2, x3, [x4], #16
	stp x2, x3, [x5], #16
	subs x6, x6, #16
	b.ne 2b
3:
	ldr x6, _fast_skip
	add x4, x4, x6
	add x5, x5, x6
	ldr x6, _fast_end
	sub x6, x6, x5
#else
	ldr	x6,  _rel_stack_size
#endif

_copy:
	ldp	x2, x3, [x4], #16
	stp	x2, x3, [x5], #16
	subs	x6, x6, #16
	b.ne	_copy
	ldr	x5, _rel_stack_base

_entry:
	br	x5

_dead: /* we should never get here */
	b	_dead

ENTRY_ALIAS(_relocated_uni)

#ifdef CONFIG_ARM64_INITRD_IN_PLACE
.align 3
_fast_prefix: .quad _ramdisk_reloc_prefix
_fast_skip: .quad _ramdisk_reloc_skip
_fast_end: .quad _reloc_end
#endif
