/* SPDX-License-Identifier: GPL-2.0-only */
#include "asmdefs.h"

.text

/* Diagnostic EL1-only vectors. Kernel entry is never resumed after a trap.
 * This physical code and stack are useful only while the MMU remains off.
 */
ENTRY(arm64_trace_exception)
	msr	daifset, #0xf
	mov	x4, x16
	mrs	x0, esr_el1
	mrs	x1, elr_el1
	mrs	x2, far_el1
	mrs	x3, spsr_el1
	adrp	x17, _stack_end
	add	x17, x17, #:lo12:_stack_end
	mov	sp, x17
	b	arm64_trace_exception_report
END(arm64_trace_exception)

.balign 2048
ENTRY_ALIAS(arm64_trace_vectors)
.set trace_slot, 0
.rept 16
	mov	x16, #trace_slot
	b	arm64_trace_exception
	.space	120
	.set trace_slot, trace_slot + 1
.endr
.size arm64_trace_vectors, .-arm64_trace_vectors
