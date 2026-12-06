// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) 2025, Victor Paul <vipollmail@gmail.com>
 */

#ifndef RAMDISK_HANDLER_H_   /* Include guard */
#define RAMDISK_HANDLER_H_

extern unsigned long ramdisk_size;
#ifdef CONFIG_ARM64_INITRD_IN_PLACE
void ramdisk_handler_set_address(void *address);
unsigned long ramdisk_handler_address(void);
#else
static inline unsigned long ramdisk_handler_address(void) { return CONFIG_RAMDISK_ENTRY; }
#endif

int ramdisk_handler_patch_dtb(const void *fdt, void *buf, int bufsize);

#endif
