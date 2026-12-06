// SPDX-License-Identifier: GPL-2.0-only
/* Temporary observation of the demonstrated EL1/MMU-off boot boundary. */
#include <lib/debug.h>
#include <main/boot.h>
#include <drivers/ramdisk-handler.h>
#include <string.h>

extern void arm64_trace_vectors(void);

static void __attribute__((noreturn)) trace_hold(void)
{
	for (;;)
		__asm__ volatile("wfe");
}

void __attribute__((noreturn)) arm64_trace_exception_report(
	unsigned long esr, unsigned long elr, unsigned long far,
	unsigned long spsr, unsigned long vector)
{
	printk(KERN_ERR, "EARLY EL1 EXCEPTION vector=%x ESR=%x EC=%x\n",
	       (unsigned int)vector, (unsigned int)esr, (unsigned int)(esr >> 26));
	printk(KERN_ERR, "ELR=%x:%x FAR=%x:%x SPSR=%x\n",
	       (unsigned int)(elr >> 32), (unsigned int)elr,
	       (unsigned int)(far >> 32), (unsigned int)far, (unsigned int)spsr);
	printk(KERN_ERR, "TRACE STOP: record screen, then return to TWRP\n");
	trace_hold();
}

void arm64_trace_prepare(void *kernel, void *dt, void *ramdisk)
{
	unsigned long el, mpidr, midr, before, after;
	const unsigned char *fdt = dt;
	__asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
	if (el != 4) {
		printk(KERN_ERR, "ENTRY TRACE requires observed EL1; refusing jump\n");
		trace_hold();
	}
	__asm__ volatile("msr vbar_el1, %0\nisb" ::
		"r"(arm64_trace_vectors) : "memory");
	printk(KERN_INFO, "ENTRY TRACE: pre-MMU EL1 exception logger armed\n");
	if (memcmp((void *)CONFIG_PAYLOAD_ENTRY, kernel, (unsigned long)&kernel_size)
#ifndef CONFIG_RAMDISK_NO_COPY
	    || memcmp((void *)ramdisk_handler_address(), ramdisk, (unsigned long)&ramdisk_size)
#endif
	    || fdt[0] != 0xd0 || fdt[1] != 0x0d || fdt[2] != 0xfe || fdt[3] != 0xed) {
		printk(KERN_ERR, "ENTRY TRACE: copied payload or FDT check FAILED\n");
		trace_hold();
	}
	printk(KERN_INFO, "ENTRY TRACE: copied kernel/initrd and FDT magic OK\n");
	__asm__ volatile("mrs %0, mpidr_el1" : "=r"(mpidr));
	__asm__ volatile("mrs %0, midr_el1" : "=r"(midr));
	printk(KERN_INFO, "ENTRY TRACE: MPIDR=%x:%x MIDR=%x\n",
	       (unsigned int)(mpidr >> 32), (unsigned int)mpidr, (unsigned int)midr);
	printk(KERN_INFO, "ENTRY TRACE: BEFORE CNTVCT read\n");
	__asm__ volatile("isb\nmrs %0, cntvct_el0\n.rept 128\nnop\n.endr\n"
			 "isb\nmrs %1, cntvct_el0" : "=&r"(before), "=r"(after) :: "memory");
	printk(KERN_INFO, "ENTRY TRACE: AFTER CNTVCT before=%x:%x after=%x:%x\n",
	       (unsigned int)(before >> 32), (unsigned int)before,
	       (unsigned int)(after >> 32), (unsigned int)after);
	printk(KERN_INFO, "ENTRY TRACE: CNTVCT delta=%x:%x\n",
	       (unsigned int)((after - before) >> 32), (unsigned int)(after - before));
	printk(KERN_INFO, "ENTRY TRACE: BRANCH NEXT Image=%x FDT=%x:%x\n",
	       (unsigned int)CONFIG_PAYLOAD_ENTRY,
	       (unsigned int)((unsigned long)dt >> 32), (unsigned int)(unsigned long)dt);
}
