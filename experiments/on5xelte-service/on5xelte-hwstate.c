// SPDX-License-Identifier: GPL-2.0-only
/*
 * Bounded read-only observations for on5xelte GPU/CPU bring-up.
 * Layout: Samsung S5E7570 pwrcal and TEM1455X, OmerKernel 7f38891.
 * No GPU/G3D CMU reads, clock changes, PMU writes or calibration export.
 */
#include <linux/bitfield.h>
#include <linux/firmware.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/kernel.h>
#include <linux/kobject.h>
#include <linux/of.h>
#include <linux/sysfs.h>

static void __iomem *cpu_cmu, *pmu_alive, *mif_cmu, *tmu;
static struct kobject *hwstate;

static const unsigned int cpu_offsets[] = {
	0x100, 0x104, 0x200, 0x204, 0x208, 0x600, 0x604, 0x608,
	0x400, 0x404, 0x408, 0x40c, 0x410, 0x414, 0x418, 0x41c,
	0x420, 0x424, 0x1000, 0x1020, 0x1024, 0x1028,
};

static ssize_t cpu_clock_state_show(struct kobject *kobj,
				    struct kobj_attribute *attr, char *buf)
{
	size_t pos = 0;
	unsigned int sample, i;

	pos += sysfs_emit_at(buf, pos, "{");
	for (sample = 0; sample < 2; sample++) {
		pos += sysfs_emit_at(buf, pos, "%s\"sample_%c\":{",
				     sample ? "," : "", 'a' + sample);
		for (i = 0; i < ARRAY_SIZE(cpu_offsets); i++)
			pos += sysfs_emit_at(buf, pos, "%s\"0x%x\":\"0x%x\"",
					     i ? "," : "", 0x10900000 + cpu_offsets[i],
					     readl(cpu_cmu + cpu_offsets[i]));
		pos += sysfs_emit_at(buf, pos, "}");
	}
	return pos + sysfs_emit_at(buf, pos, "}\n");
}

static ssize_t gpu_power_state_show(struct kobject *kobj,
				    struct kobj_attribute *attr, char *buf)
{
	u32 before, config, option, mux, div, mux_status, gate, after;

	before = readl(pmu_alive + 0x4004);
	config = readl(pmu_alive + 0x4000);
	option = readl(pmu_alive + 0x4008);
	/* MIF and PMU-alive are already active; G3D may be completely off. */
	mux = readl(mif_cmu + 0x228);
	div = readl(mif_cmu + 0x424);
	mux_status = readl(mif_cmu + 0x628);
	gate = readl(mif_cmu + 0x830);
	after = readl(pmu_alive + 0x4004);
	return sysfs_emit(buf, "{\"config\":%u,\"status_before\":%u,"
		"\"status_after\":%u,\"option\":%u,\"mif_mux\":%u,"
		"\"mif_div\":%u,\"mif_mux_status\":%u,\"mif_gate\":%u,"
		"\"gpu_mmio_accessed\":false}\n",
		config, before, after, option, mux, div, mux_status, gate);
}

static ssize_t thermal_observation_show(struct kobject *kobj,
					struct kobj_attribute *attr, char *buf)
{
	u32 control, status, trim, code, ptat, configured_ptat;
	int trim25, trim85, temp;
	bool two_point;

	control = readl(tmu + 0x20);
	status = readl(tmu + 0x28);
	if (!(control & BIT(0)) || (status & (BIT(0) | BIT(12))) != (BIT(0) | BIT(12)))
		return sysfs_emit(buf, "{\"available\":false,\"control\":%u,"
			"\"status\":%u,\"reason\":\"firmware sensor disabled or invalid\"}\n",
			control, status);
	/* Trim is consumed privately. Never expose per-unit calibration. */
	trim = readl(tmu);
	trim25 = FIELD_GET(GENMASK(8, 0), trim);
	trim85 = FIELD_GET(GENMASK(17, 9), trim);
	two_point = trim & BIT(23);
	ptat = FIELD_GET(GENMASK(20, 18), trim);
	if (!ptat)
		ptat = 1; /* exact board default; validate programmed PTAT below */
	configured_ptat = FIELD_GET(GENMASK(22, 20), readl(tmu + 0x24));
	if (!trim25 || configured_ptat != ptat || (two_point && trim85 <= trim25))
		return sysfs_emit(buf, "{\"available\":false,"
			"\"reason\":\"calibration or programmed PTAT not qualified\"}\n");
	code = readl(tmu + 0x40) & GENMASK(8, 0);
	if (two_point)
		temp = ((int)code - trim25) * 60000 / (trim85 - trim25) + 25000;
	else
		temp = ((int)code - trim25 + 25) * 1000;
	if (readl(tmu + 0x20) != control || readl(tmu + 0x28) != status)
		return -EAGAIN;
	if (temp < -40000 || temp > 150000)
		return -ERANGE;
	return sysfs_emit(buf, "{\"available\":true,\"millidegrees_celsius\":%d,"
		"\"calibration\":\"%s\",\"limiter_qualified\":false}\n",
		temp, two_point ? "two-point" : "one-point");
}

static struct kobj_attribute cpu_clock_state_attr = __ATTR_RO(cpu_clock_state);
static struct kobj_attribute gpu_power_state_attr = __ATTR_RO(gpu_power_state);
static struct kobj_attribute thermal_observation_attr = __ATTR_RO(thermal_observation);
static struct attribute *hwstate_attrs[] = {
	&cpu_clock_state_attr.attr, &gpu_power_state_attr.attr,
	&thermal_observation_attr.attr, NULL,
};
static const struct attribute_group hwstate_group = { .attrs = hwstate_attrs };

static int __init on5xelte_hwstate_init(void)
{
	int ret;

	if (!of_machine_is_compatible("samsung,on5xelte"))
		return 0;
	cpu_cmu = ioremap(0x10900000, 0x1100);
	pmu_alive = ioremap(0x11c80000, 0x4100);
	mif_cmu = ioremap(0x10460000, 0x1000);
	tmu = ioremap(0x10130000, 0x200);
	if (!cpu_cmu || !pmu_alive || !mif_cmu || !tmu) {
		ret = -ENOMEM;
		goto unmap;
	}
	hwstate = kobject_create_and_add("on5xelte-hwstate", firmware_kobj);
	if (!hwstate) {
		ret = -ENOMEM;
		goto unmap;
	}
	ret = sysfs_create_group(hwstate, &hwstate_group);
	if (!ret)
		return 0;
	kobject_put(hwstate);
unmap:
	iounmap(tmu);
	iounmap(mif_cmu);
	iounmap(pmu_alive);
	iounmap(cpu_cmu);
	return ret;
}
late_initcall(on5xelte_hwstate_init);
