// SPDX-License-Identifier: GPL-2.0-only
#include <stdint.h>
#include <lib/libfdt/libfdt.h>
#include <main/boot-timing.h>
uint64_t validloader_boot_ticks[5];
uint64_t validloader_incoming_base;
void boot_timing_mark(unsigned phase)
{
    uint64_t ticks;
    __asm__ volatile("isb; mrs %0, cntvct_el0" : "=r"(ticks) :: "memory");
    if (phase < 5) validloader_boot_ticks[phase] = ticks;
}
int boot_timing_publish(void *dt)
{
    uint64_t frequency; fdt64_t ticks[5]; int length;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(frequency));
    if (!frequency) {
        int timer = fdt_node_offset_by_compatible(dt, -1, "arm,armv8-timer");
        const fdt32_t *rate = fdt_getprop(dt, timer, "clock-frequency", &length);
        if (!rate || length != 4) return -1;
        frequency = fdt32_to_cpu(*rate);
    }
    if (!frequency) return -1;
    for (unsigned i=0;i<5;i++) ticks[i]=cpu_to_fdt64(validloader_boot_ticks[i]);
    int chosen=fdt_path_offset(dt,"/chosen");
    if (chosen<0 || fdt_setprop(dt,chosen,"validloader,boot-timing-ticks",ticks,sizeof(ticks))) return -1;
    chosen=fdt_path_offset(dt,"/chosen");
    if (fdt_setprop_u64(dt,chosen,"validloader,boot-counter-hz",frequency)) return -1;
    return fdt_setprop_u64(dt,chosen,"validloader,incoming-image-base",validloader_incoming_base);
}
