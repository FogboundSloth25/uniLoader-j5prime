/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef VALIDLOADER_INITRD_LAYOUT_H
#define VALIDLOADER_INITRD_LAYOUT_H
#include <stdint.h>
#include <lib/libfdt/libfdt.h>
extern char __bss_start[], __bss_end[], _stack_end[];
#ifndef VALIDLOADER_SCRATCH_START
#define VALIDLOADER_SCRATCH_START ((unsigned long)__bss_start)
#define VALIDLOADER_SCRATCH_BYTES ((unsigned long)__bss_end-(unsigned long)__bss_start)
#define VALIDLOADER_STACK_START ((unsigned long)_stack_end-4096)
#endif
static inline int initrd_overlap(uint64_t a, uint64_t size, uint64_t b, uint64_t length)
{
    return size && length && (size > ~0ULL-a || length > ~0ULL-b ||
                            (a < b+length && b < a+size));
}
static inline uint64_t initrd_be64(const void *data)
{
    const volatile unsigned char *p=data;uint64_t value=0;
    for(int i=0;i<8;i++) value=(value<<8)|p[i];
    return value;
}
static inline uint64_t initrd_cells(const fdt32_t *p, int cells)
{
    uint64_t value=0;
    for(int i=0;i<cells;i++) value=(value<<32)|fdt32_to_cpu(p[i]);
    return value;
}
/* Returns 1 for containment/overlap, 0 for no match, -1 for malformed reg. */
static inline int initrd_reg_match(const void *dt,int node,uint64_t a,uint64_t n,int contain)
{
    int parent=fdt_parent_offset(dt,node),length;
    int cell_length,ac=-1,sc=-1;
    const fdt32_t *cells=fdt_getprop(dt,parent,"#address-cells",&cell_length);
    if(cells && cell_length==4) ac=fdt32_to_cpu(*cells);
    cells=fdt_getprop(dt,parent,"#size-cells",&cell_length);
    if(cells && cell_length==4) sc=fdt32_to_cpu(*cells);
    const fdt32_t *reg=fdt_getprop(dt,node,"reg",&length);
    if(!reg) return contain ? -1 : 0;
    if(ac<1 || ac>2 || sc<1 || sc>2 || length<=0 || length%((ac+sc)*4)) return -1;
    for(int i=0;i<length/4;i+=ac+sc) {
        uint64_t start=initrd_cells(reg+i,ac),size=initrd_cells(reg+i+ac,sc);
        if(size>~0ULL-start) return -1;
        if(contain ? (a>=start && a+n<=start+size) : initrd_overlap(a,n,start,size)) return 1;
    }
    return 0;
}
static inline int retained_initrd_safe(const void *dt,const void *image,uint64_t image_bytes,
                                      uint64_t address,uint64_t bytes)
{
    if(fdt_check_header(dt) || !bytes || (address&4095) || address>~0ULL-4095 || bytes>~0ULL-address-4095 || image_bytes<64) return 0;
    uint64_t end=(address+bytes+4095)&~4095ULL,span=end-address,memory=0;
    int chosen=fdt_path_offset(dt,"/chosen"),length;
    const fdt64_t *start=fdt_getprop(dt,chosen,"linux,initrd-start",&length);
    if(!start || length!=8 || initrd_be64(start)!=address) return 0;
    const fdt64_t *finish=fdt_getprop(dt,chosen,"linux,initrd-end",&length);
    if(!finish || length!=8 || initrd_be64(finish)!=address+bytes) return 0;
    const unsigned char *header=image;
    if(header[56]!='A' || header[57]!='R' || header[58]!='M' || header[59]!=0x64) return 0;
    for(int i=7;i>=0;i--) memory=(memory<<8)|header[16+i];
    if(memory<image_bytes) memory=image_bytes;
    if(initrd_overlap(address,span,CONFIG_PAYLOAD_ENTRY,memory) ||
       initrd_overlap(address,span,(unsigned long)dt,CONFIG_FDT_BUF_SIZE) ||
       initrd_overlap(address,span,VALIDLOADER_SCRATCH_START,VALIDLOADER_SCRATCH_BYTES) ||
       initrd_overlap(address,span,VALIDLOADER_STACK_START,4096)) return 0;
    int contained=0,node=-1;
    while((node=fdt_node_offset_by_prop_value(dt,node,"device_type","memory",7))>=0) {
        int status_length;const char *status=fdt_getprop(dt,node,"status",&status_length);
        if(status && status_length==9 && !memcmp(status,"disabled",9)) continue;
        int match=initrd_reg_match(dt,node,address,span,1);
        if(match<0) return 0;
        contained|=match;
    }
    if(!contained) return 0;
    for(int i=0;i<fdt_num_mem_rsv(dt);i++) {
        uint64_t a,n;
        if(fdt_get_mem_rsv(dt,i,&a,&n) || initrd_overlap(address,span,a,n)) return 0;
    }
    int reserved=fdt_path_offset(dt,"/reserved-memory");
    if(reserved>=0) {
        int ranges_length;const void *ranges=fdt_getprop(dt,reserved,"ranges",&ranges_length);
        if(!ranges || ranges_length!=0) return 0;
    }
    if(reserved>=0) for(node=fdt_first_subnode(dt,reserved);node>=0;node=fdt_next_subnode(dt,node)) {
        int length;const char *status=fdt_getprop(dt,node,"status",&length);
        if(status && length==9 && !memcmp(status,"disabled",9)) continue;
        if(initrd_reg_match(dt,node,address,span,0)!=0) return 0;
    }
    return 1;
}
#endif
