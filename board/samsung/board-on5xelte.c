// SPDX-License-Identifier: GPL-2.0-only

#include <board.h>

/*
 * Compile-only target: no guessed framebuffer address or MMIO writes.
 * Boot-time hardware initialization must be qualified on ON5XELTE before use.
 */
struct board_data board_ops = {
	.name = "samsung-on5xelte-compile-only",
};
