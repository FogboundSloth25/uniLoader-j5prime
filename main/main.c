// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) 2022, Ivaylo Ivanov <ivo.ivanov.ivanov1@gmail.com>
 */

#include <board.h>
#include <drivers/framework.h>
#include <lib/console.h>
#include <main/boot.h>
#include <main/boot-timing.h>
#include <main/main.h>
#include <lib/debug.h>

extern struct board_data board_ops;

static void print_splash(void)
{
	printk(KERN_INFO, "            _ _     _ _                 _\n");
	printk(KERN_INFO, "__   ____ _| (_) __| | | ___   __ _  __| | ___ _ __\n");
	printk(KERN_INFO, "\\ \\ / / _` | | |/ _` | |/ _ \\ / _` |/ _` |/ _ \\ '__|\n");
	printk(KERN_INFO, " \\ V / (_| | | | (_| | | (_) | (_| | (_| |  __/ |\n");
	printk(KERN_INFO, "  \\_/ \\__,_|_|_|\\__,_|_|\\___/ \\__,_|\\__,_|\\___|_|\n");
	printk(KERN_INFO, "because bootloader shouldn't be complicated.\n");

	printk(KERN_INFO, "passed board initialization\n");
	printk(KERN_INFO, "welcome to validloader %s on %s\n", VER_TAG, board_ops.name);
}

void main(void* dt, void* kernel, void* ramdisk)
{
	early_console_init();
	INITCALL(board_ops.ops.early_init);

	driver_probe_all(board_ops.devices, board_ops.num_devices);
	boot_timing_mark(2);

	print_splash();

	INITCALL(board_ops.ops.late_init);

#ifdef CONFIG_EMBED_LINUX
	boot_kernel(dt, kernel, ramdisk);
#else
	printk(KERN_NOTICE, "DIAGNOSTIC READY - validloader is running\n");
	printk(KERN_NOTICE, "No Linux payload. Holding here; reset to exit.\n");
	HANG();
#endif

	// todo: reset the board?
	printk(KERN_EMERG, "Something wrong happened, we shouldn't be here. Hanging....\n");
	HANG();
}
