/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef VALIDLOADER_BOOT_TIMING_H
#define VALIDLOADER_BOOT_TIMING_H
#ifdef CONFIG_ARM64_BOOT_TIMING
void boot_timing_mark(unsigned phase);
int boot_timing_publish(void *dt);
#else
static inline void boot_timing_mark(unsigned phase) { (void)phase; }
static inline int boot_timing_publish(void *dt) { (void)dt; return 0; }
#endif
#endif
