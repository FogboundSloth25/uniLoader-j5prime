// SPDX-License-Identifier: GPL-2.0-only

#include <board.h>
#include <util.h>
#include <drivers/framework.h>
#include <lib/debug.h>
#include <lib/simplefb.h>

#ifdef CONFIG_SIMPLE_FB
/*
 * Read the bootloader's existing video-mode window. Register definitions:
 * OmerKernel 7f38891b4b11370a58c58df8ab9e2f2e08f834d8,
 * drivers/video/fbdev/exynos/decon_7570/regs-decon.h and
 * drivers/iommu/exynos-iommu.h. No panel, clock, IOMMU or DECON writes.
 */
#define DECON_BASE 0x14830000UL
#define DISP_SYSMMU_BASE 0x14860000UL

static struct video_info on5xelte_fb;
static unsigned int window_control;

static unsigned int reg_read(unsigned long base, unsigned int offset)
{
	return *(volatile unsigned int *)(base + offset);
}

static int on5xelte_fb_init(void)
{
	unsigned int address, mode, height, end;

	/* An enabled/blocked MMU makes VIDW_ADD0 an untrusted IOVA. */
	if (reg_read(DISP_SYSMMU_BASE, 0x0) != 0)
		return -1;
	if ((reg_read(DECON_BASE, 0x0) & 3) != 3)
		return -1;
	window_control = reg_read(DECON_BASE, 0x50);
	if (!(window_control & 1) || (reg_read(DECON_BASE, 0x340) & (1U << 24)))
		return -1;
	/* simplefb needs contiguous lines, no crop and a full-screen window. */
	if (reg_read(DECON_BASE, 0x130) != 720 ||
	    reg_read(DECON_BASE, 0x170) || reg_read(DECON_BASE, 0x174) ||
	    reg_read(DECON_BASE, 0x230))
		return -1;
	height = reg_read(DECON_BASE, 0x134);
	end = reg_read(DECON_BASE, 0x234);
	if (height < 1280 || height > 2560 ||
	    ((end >> 13) & 0x1fff) != 719 || (end & 0x1fff) != 1279)
		return -1;

	mode = (window_control >> 2) & 0x1f;
	on5xelte_fb.stride = 4; /* simplefb expresses bytes per pixel */
	switch (mode) {
	case 0: case 4:
		on5xelte_fb.format = FB_FORMAT_ARGB8888;
		break;
	case 1: case 5:
		on5xelte_fb.format = FB_FORMAT_ABGR8888;
		break;
	case 3: case 7:
		on5xelte_fb.format = FB_FORMAT_BGRA8888;
		break;
	case 8:
		on5xelte_fb.format = FB_FORMAT_RGB565;
		on5xelte_fb.stride = 2;
		break;
	default:
		return -1;
	}
	address = reg_read(DECON_BASE, 0x880);
	/* Stock DT: free DRAM interval between TIMA and camera reservations.
	 * Excludes our 0x47000000 image and every declared upper reservation.
	 * Reject unknown mappings rather than trying a sibling's fixed address.
	 */
	if (address < 0x53000000 || (address & 3) ||
	    address > 0x710ef000 - 720 * 1280 * on5xelte_fb.stride)
		return -1;
	on5xelte_fb.width = 720;
	on5xelte_fb.height = 1280;
	on5xelte_fb.address = (void *)(unsigned long)address;
	return 0;
}

static int on5xelte_report(void)
{
	printk(KERN_INFO, "ON5XELTE inherited framebuffer: %p, WINCON=%x\n",
	       on5xelte_fb.address, window_control);
	printk(KERN_INFO, "Display state preserved; no DECON configuration writes\n");
	return 0;
}

static const struct device on5xelte_devices[] = {
	{ "simplefb", &on5xelte_fb, "fb" },
};
#endif

struct board_data board_ops = {
	.name = "samsung-on5xelte",
#ifdef CONFIG_SIMPLE_FB
	.ops = {
		.early_init = on5xelte_fb_init,
		.late_init = on5xelte_report,
	},
	.devices = on5xelte_devices,
	.num_devices = ARRAY_SIZE(on5xelte_devices),
#endif
};
