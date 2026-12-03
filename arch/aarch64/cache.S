/* SPDX-License-Identifier: GPL-2.0-only */
/* Cortex-A53 ARMv8.0 cache preparation; no FEAT_CCIDX assumption. */
#include "asmdefs.h"

.text

/* Leaf AAPCS64 function. The caller has verified EL1/EL2 and MMU off.
 * No stack or data accesses occur while disabling and cleaning the cache.
 * Retain all SCTLR bits except C; clean/invalidate every data/unified level
 * by set/way after disabling allocation, as in U-Boot's ARMv8 path.
 */
ENTRY(arm64_dcache_disable)
	msr	daifset, #0xf
	dsb	sy
	mrs	x0, CurrentEL
	cmp	x0, #8
	b.eq	1f
	mrs	x1, sctlr_el1
	bic	x1, x1, #4
	msr	sctlr_el1, x1
	b	2f
1:	mrs	x1, sctlr_el2
	bic	x1, x1, #4
	msr	sctlr_el2, x1
2:	isb
	dsb	sy
	mrs	x2, clidr_el1
	ubfx	x3, x2, #24, #3
	mrs	x6, csselr_el1
	mov	x4, #0
3:	cmp	x4, x3
	b.hs	7f
	add	x5, x4, x4, lsl #1
	lsr	x5, x2, x5
	and	x5, x5, #7
	cmp	x5, #2
	b.lo	6f
	lsl	x5, x4, #1
	msr	csselr_el1, x5
	isb
	mrs	x7, ccsidr_el1
	ubfx	x8, x7, #0, #3
	add	x8, x8, #4
	ubfx	x9, x7, #3, #10
	ubfx	x10, x7, #13, #15
	clz	w11, w9
	mov	x13, x10
4:	mov	x12, x9
5:	lsl	x14, x12, x11
	orr	x14, x14, x5
	lsl	x15, x13, x8
	orr	x14, x14, x15
	dc	cisw, x14
	subs	x12, x12, #1
	b.ge	5b
	subs	x13, x13, #1
	b.ge	4b
6:	add	x4, x4, #1
	b	3b
7:	msr	csselr_el1, x6
	dsb	sy
	isb
	ret
END(arm64_dcache_disable)

/* x0=start, x1=end (exclusive); clean to PoC by VA for system caches. */
ENTRY(arm64_clean_range_poc)
	cmp	x0, x1
	b.hs	2f
	mrs	x3, ctr_el0
	ubfx	x3, x3, #16, #4
	mov	x2, #4
	lsl	x2, x2, x3
	sub	x3, x2, #1
	bic	x0, x0, x3
1:	dc	civac, x0
	add	x0, x0, x2
	cmp	x0, x1
	b.lo	1b
2:	dsb	sy
	ret
END(arm64_clean_range_poc)
