// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <linux/kd.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "font.h"

#define W 720
#define H 1280
#define DEVICES 16
#define SLOTS 32
#define LINES 18
#define NBIT (8U * sizeof(unsigned long))
#define WORDS(n) (((n) + NBIT) / NBIT)
static const unsigned codes[] = {KEY_VOLUMEUP, KEY_VOLUMEDOWN, KEY_HOMEPAGE, KEY_POWER};
static const char *key_names[] = {"vol+", "vol-", "home_button", "power_button"};
static const char *pages[] = {"SYSTEM", "BUTTONS", "TOUCH", "DISPLAY", "EVENTS"};
struct contact { int id, x, y; };
struct device {
    int fd, slot, slots, lost, direct, single, mono;
    char path[64], name[128];
    struct input_absinfo ax, ay;
    unsigned long keys[WORDS(KEY_MAX)];
    int state[4];
    struct contact cur[SLOTS], prev[SLOTS];
};
struct model {
    struct device dev[DEVICES];
    int ndev, page, preview, dirty, available[4], state[4], contacts;
    unsigned press[4], release[4], repeats[4], frames, drops, touch_present;
    int last_x, last_y, hit[12][8];
    int64_t last_move_ms, combo_start_ms;
    int combo_latched;
    char log[LINES][81], usb[80], cpu[80], ram[80], status[80], hostname[80], soc[80];
    unsigned log_at;
    FILE *events;
};
static uint32_t canvas[W * H];
static volatile sig_atomic_t stopped;
static void stop(int sig) { (void)sig; stopped = 1; }
static int bit(const unsigned long *a, unsigned k) { return !!(a[k/NBIT] & (1UL << (k%NBIT))); }
static void emit(struct model *m, const char *fmt, ...)
{
    char message[81]; struct timespec t; va_list ap;
    clock_gettime(CLOCK_MONOTONIC, &t);
    va_start(ap,fmt); vsnprintf(message,sizeof(message),fmt,ap); va_end(ap);
    snprintf(m->log[m->log_at++ % LINES],81,"[%lld.%07ld] %.48s",(long long)t.tv_sec,t.tv_nsec/100,message);
    if (m->events && ftell(m->events)>=1048576) { fclose(m->events);rename("/run/validloader-lab/events.log","/run/validloader-lab/events.previous.log");m->events=fopen("/run/validloader-lab/events.log","w"); }
    if (m->events) { fprintf(m->events,"[%lld.%07ld] %s\n",(long long)t.tv_sec,t.tv_nsec/100,message); fflush(m->events); }
    m->dirty=1;
}
static int scale(int v, const struct input_absinfo *a, int size)
{
    if (a->maximum <= a->minimum) return 0;
    int64_t n=(int64_t)v-a->minimum, d=(int64_t)a->maximum-a->minimum;
    if (n<0) n=0; if (n>d) n=d;
    return (int)(n*(size-1)/d);
}
static void contacts_clear(struct device *d)
{
    for (int s=0;s<SLOTS;s++) d->cur[s].id=d->prev[s].id=-1;
}
/* Snapshot/resync never invents press/release edges or touch trajectories. */
static int snapshot(struct model *m, struct device *d)
{
    unsigned long held[WORDS(KEY_MAX)]={0};
    if (d->fd>=0 && ioctl(d->fd,EVIOCGKEY(sizeof(held)),held)<0) return -1;
    for (unsigned k=0;k<4;k++) if (bit(d->keys,codes[k])) {
        d->state[k]=bit(held,codes[k]); m->state[k]=d->state[k];
        emit(m,"STATE %s = %d (snapshot)",key_names[k],d->state[k]);
    }
    if (d->direct && !d->single && d->fd>=0) {
        int values[SLOTS+1]; unsigned attrs[]={ABS_MT_TRACKING_ID,ABS_MT_POSITION_X,ABS_MT_POSITION_Y};
        for (unsigned a=0;a<3;a++) {
            memset(values,0,sizeof(values)); values[0]=(int)attrs[a];
            if (ioctl(d->fd,EVIOCGMTSLOTS((d->slots+1)*sizeof(int)),values)<0) return -1;
            for (int s=0;s<d->slots;s++) {
                if (a==0) d->cur[s].id=values[s+1];
                if (a==1) d->cur[s].x=values[s+1];
                if (a==2) d->cur[s].y=values[s+1];
            }
        }
        struct input_absinfo slot;
        if (ioctl(d->fd,EVIOCGABS(ABS_MT_SLOT),&slot)<0 || slot.value<0 || slot.value>=d->slots) return -1;
        d->slot=slot.value;
    } else if (d->single && d->fd>=0) {
        struct input_absinfo x,y;
        if (ioctl(d->fd,EVIOCGABS(ABS_X),&x)<0 || ioctl(d->fd,EVIOCGABS(ABS_Y),&y)<0) return -1;
        d->cur[0]=(struct contact){bit(held,BTN_TOUCH)?0:-1,x.value,y.value};
    }
    memcpy(d->prev,d->cur,sizeof(d->cur)); emit(m,"INPUT synchronized: %.40s",d->name); return 0;
}
static void frame(struct model *m, struct device *d)
{
    struct timespec time;clock_gettime(CLOCK_MONOTONIC,&time);int64_t ms=(int64_t)time.tv_sec*1000+time.tv_nsec/1000000;
    int active=0;
    for (int s=0;s<d->slots;s++) {
        struct contact *c=&d->cur[s], *p=&d->prev[s];
        int x=scale(c->x,&d->ax,W), y=scale(c->y,&d->ay,H);
        if (c->id>=0) {
            active++; m->last_x=x; m->last_y=y;
            if (y>=240 && y<1056) m->hit[(y-240)*12/816][x*8/W]=1;
        }
        if (p->id>=0 && p->id!=c->id) emit(m,"TOUCH up slot=%d id=%d",s,p->id);
        if (c->id>=0 && c->id!=p->id) {
            emit(m,"TOUCH down slot=%d id=%d raw=%d,%d px=%d,%d",s,c->id,c->x,c->y,x,y);
            if (y>=1152) m->page=x*5/W;
        }
        if(c->id>=0 && c->id==p->id && (c->x!=p->x || c->y!=p->y) && ms-m->last_move_ms>=100) {emit(m,"TOUCH move slot=%d id=%d raw=%d,%d px=%d,%d",s,c->id,c->x,c->y,x,y);m->last_move_ms=ms;}
        *p=*c;
    }
    (void)active;
    m->contacts=0;
    for (int n=0;n<m->ndev;n++) if (!m->dev[n].lost)
        for (int s=0;s<m->dev[n].slots;s++) m->contacts+=m->dev[n].cur[s].id>=0;
    m->frames++; m->dirty=1;
}
static int feed(struct model *m, struct device *d, const struct input_event *e)
{
    if (d->lost) {
        if (e->type==EV_SYN && e->code==SYN_REPORT) {
            if (snapshot(m,d)<0) return -1;
            d->lost=0; emit(m,"RESYNC complete; prior edges unknown");
        }
        return 0;
    }
    if (e->type==EV_SYN && e->code==SYN_DROPPED) {
        d->lost=1; m->drops++; emit(m,"SYN_DROPPED: discard until sync"); return 0;
    }
    if (e->type==EV_KEY) {
        for (unsigned k=0;k<4;k++) if (e->code==codes[k] && bit(d->keys,codes[k])) {
            if (e->value==2) { m->repeats[k]++; emit(m,"%s repeat",key_names[k]); }
            else if ((e->value==0 || e->value==1) && d->state[k]!=e->value) {
                d->state[k]=m->state[k]=e->value;
                if (e->value) m->press[k]++; else m->release[k]++;
                emit(m,"%s = %d",key_names[k],e->value);
            }
        }
        if (d->single && e->code==BTN_TOUCH) d->cur[0].id=e->value?0:-1;
    }
    if (e->type==EV_ABS && d->direct) {
        if (e->code==ABS_MT_SLOT) {
            if (e->value<0 || e->value>=d->slots) return -1;
            d->slot=e->value;
        }
        if (e->code==ABS_MT_TRACKING_ID) d->cur[d->slot].id=e->value;
        if (e->code==ABS_MT_POSITION_X || (d->single && e->code==ABS_X)) d->cur[d->slot].x=e->value;
        if (e->code==ABS_MT_POSITION_Y || (d->single && e->code==ABS_Y)) d->cur[d->slot].y=e->value;
    }
    if (e->type==EV_SYN && e->code==SYN_REPORT && d->direct) frame(m,d);
    return 0;
}
static void navigate(struct model *m,int64_t ms)
{
    if(m->available[0] && m->available[1] && m->state[0] && m->state[1]) {
        if(!m->combo_start_ms)m->combo_start_ms=ms;
        if(!m->combo_latched && ms-m->combo_start_ms>=1000) {
            m->page=(m->page+1)%5;m->combo_latched=1;emit(m,"UI page = %s",pages[m->page]);
        }
    } else {m->combo_start_ms=0;m->combo_latched=0;}
}
static void rectangle(int x,int y,int w,int h,uint32_t color)
{
    for (int j=y;j<y+h;j++) for (int i=x;i<x+w;i++)
        if (i>=0 && j>=0 && i<W && j<H) canvas[j*W+i]=color;
}
static void text(int x,int y,int size,uint32_t color,const char *fmt,...)
{
    char s[128]; va_list ap; va_start(ap,fmt); vsnprintf(s,sizeof(s),fmt,ap); va_end(ap);
    for (unsigned n=0;s[n];n++) {
        unsigned c=(unsigned char)s[n]; if (c<32 || c>126) c='?';
        for (int row=0;row<16;row++) for (int col=0;col<8;col++)
            if (letters[font_index((char)c)][row] & (0x80U>>col)) rectangle(x+(int)n*8*size+col*size,y+row*size,size,size,color);
    }
}
#define BG 0x0b1017
#define PANEL 0x151f2c
#define FG 0xeaf2fa
#define MUTED 0x91a3b9
#define CYAN 0x63dbec
#define GREEN 0x71dfac
#define AMBER 0xffc879
static void card(int y,const char *label,const char *value,uint32_t color)
{
    rectangle(24,y,672,106,PANEL); text(44,y+14,1,MUTED,"%s",label); text(44,y+46,2,color,"%.39s",value);
}
static void render(struct model *m)
{
    rectangle(0,0,W,H,BG); rectangle(0,0,W,7,CYAN);
    text(28,34,3,FG,"VALIDLOADER"); text(510,48,1,CYAN,"HARDWARE LAB");
    text(28,98,1,MUTED,"SM-G570F / ON5XELTE / LINUX ARM64");
    text(28,145,2,CYAN,"%s",pages[m->page]);
    if (m->page==0) {
        card(220,"SYSTEM ON CHIP",m->soc,FG); card(342,"CPU ONLINE",m->cpu,GREEN);
        card(464,"MEMORY",m->ram,FG); card(586,"USB / SSH SERVICE",m->usb,CYAN);
        card(708,"HOSTNAME",m->hostname,FG);
        char value[80]; snprintf(value,sizeof(value),"%d input devices / %u touch",m->ndev,m->touch_present); card(830,"INPUT DISCOVERY",value,FG);
        text(28,974,1,MUTED,"LAST EVENT");
        text(28,1008,1,AMBER,"%.79s",m->log_at?m->log[(m->log_at-1)%LINES]:"Waiting for physical input");
        text(28,1072,1,MUTED,"SSH stays active while this UI runs.");
    } else if (m->page==1) {
        for (unsigned k=0;k<4;k++) {
            int y=220+(int)k*174; rectangle(24,y,672,152,PANEL);
            text(44,y+17,2,FG,"%s",key_names[k]);
            const char *state=!m->available[k]?"UNAVAILABLE":m->state[k]?"PRESSED = 1":"RELEASED = 0";
            text(44,y+63,2,!m->available[k]?MUTED:m->state[k]?GREEN:CYAN,"%s",state);
            text(44,y+118,1,MUTED,"code=%u  down=%u  up=%u  repeat=%u",codes[k],m->press[k],m->release[k],m->repeats[k]);
        }
        text(28,966,1,MUTED,"Unavailable means no matching input capability.");
        text(28,1000,1,MUTED,"Initial state is not counted as a key edge.");
    } else if (m->page==2) {
        if (!m->touch_present) {
            card(240,"TOUCH CONTROLLER","UNAVAILABLE",AMBER);
            text(28,386,1,MUTED,"No direct touchscreen input device is bound.");
            text(28,420,1,MUTED,"RMI4 driver integration is still required.");
        } else {
            for (int y=0;y<12;y++) for (int x=0;x<8;x++)
                rectangle(24+x*84,240+y*68,81,65,m->hit[y][x]?0x1e6259:PANEL);
            for (int n=0;n<m->ndev;n++) for (int s=0;s<m->dev[n].slots;s++) {
                struct device *d=&m->dev[n]; if (d->lost || d->cur[s].id<0) continue;
                int x=scale(d->cur[s].x,&d->ax,W),y=scale(d->cur[s].y,&d->ay,H);
                rectangle(x-18,y-2,37,5,CYAN);rectangle(x-2,y-18,5,37,CYAN);
                text(x+8,y+8,1,FG,"%d",s);
            }
        }
        text(28,1090,1,FG,"contacts=%d  x=%d y=%d  frames=%u",m->contacts,m->last_x,m->last_y,m->frames);
    } else if (m->page==3) {
        uint32_t colors[]={0xff0000,0x00ff00,0x0000ff,0xffffff,0x000000,0xff00ff};
        for (int i=0;i<6;i++) rectangle(24+i*112,230,112,310,colors[i]);
        for (int x=0;x<672;x++) { uint32_t g=(uint32_t)(x*255/671);rectangle(24+x,572,1,180,g*0x010101); }
        for (int y=0;y<8;y++) for (int x=0;x<14;x++) rectangle(24+x*48,788+y*32,48,32,(x+y)%2?FG:BG);
        text(28,1080,1,MUTED,"RGB / gray ramp / checkerboard. No brightness change.");
    } else {
        for (unsigned row=0;row<LINES;row++) {
            unsigned first=m->log_at>LINES?m->log_at-LINES:0;
            if (first+row>=m->log_at) break;
            text(28,220+(int)row*44,1,row==LINES-1?CYAN:FG,"%.80s",m->log[(first+row)%LINES]);
        }
        text(28,1060,1,MUTED,"Log: /run/validloader-lab/events.log");
        text(28,1090,1,MUTED,"SYN_DROPPED=%u; snapshots are not edges",m->drops);
    }
    text(28,1122,1,MUTED,"Hold Vol+ and Vol- together 1s: next page");
    for (int i=0;i<5;i++) {
        rectangle(8+i*144,1152,136,64,i==m->page?0x245269:PANEL);
        text(16+i*144,1177,1,i==m->page?CYAN:MUTED,"%s",pages[i]);
    }
    text(28,1240,1,MUTED,"%s",m->preview?"RENDER PREVIEW / NO HARDWARE ACCEPTANCE":"LIVE HARDWARE / KEY-ONLY USB SSH");
}
static void read_line(const char *path,char *out,size_t n)
{
    FILE *f=fopen(path,"r"); if (!f) { snprintf(out,n,"Unavailable"); return; }
    if (!fgets(out,(int)n,f)) snprintf(out,n,"Unavailable"); fclose(f); out[strcspn(out,"\r\n")]=0;
}
static void refresh(struct model *m)
{
    char buf[256]; read_line("/sys/devices/system/cpu/online",m->cpu,sizeof(m->cpu));
    read_line("/proc/sys/kernel/hostname",m->hostname,sizeof(m->hostname));
    read_line("/etc/validloader-soc",m->soc,sizeof(m->soc));
    FILE *f=fopen("/proc/meminfo","r"); unsigned long total=0,avail=0;
    if (f) { while(fgets(buf,sizeof(buf),f)) { sscanf(buf,"MemTotal: %lu kB",&total);sscanf(buf,"MemAvailable: %lu kB",&avail); } fclose(f); }
    snprintf(m->ram,sizeof(m->ram),"%lu MiB total / %lu MiB available",total/1024,avail/1024);
    read_line("/run/validloader/usb-status",m->usb,sizeof(m->usb));
    int fd=open("/run/validloader-lab/page",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if (fd>=0) { ssize_t n=read(fd,buf,sizeof(buf)-1);close(fd);unlink("/run/validloader-lab/page");if(n>0) {buf[n]=0;for(int p=0;p<5;p++) if(!strncasecmp(buf,pages[p],strlen(pages[p])))m->page=p;} }
    m->dirty=1;
}
static void discover(struct model *m)
{
    for(int i=0;i<m->ndev;) { if(m->dev[i].fd<0) { memmove(&m->dev[i],&m->dev[i+1],(size_t)(m->ndev-i-1)*sizeof(m->dev[0]));m->ndev--; }else i++; }
    memset(m->available,0,sizeof(m->available));m->touch_present=0;
    for(int n=0;n<m->ndev;n++) {m->touch_present+=m->dev[n].direct;for(unsigned k=0;k<4;k++)m->available[k]|=bit(m->dev[n].keys,codes[k]);}
    glob_t g={0}; if (glob("/dev/input/event*",0,NULL,&g)) return;
    for (size_t n=0;n<g.gl_pathc && m->ndev<DEVICES;n++) {
        int exists=0;for(int i=0;i<m->ndev;i++)exists|=!strcmp(m->dev[i].path,g.gl_pathv[n]);if(exists)continue;
        struct device d={.fd=open(g.gl_pathv[n],O_RDONLY|O_NONBLOCK|O_CLOEXEC),.slots=0};
        if(d.fd<0)continue;
        unsigned long props[WORDS(INPUT_PROP_MAX)]={0},abs[WORDS(ABS_MAX)]={0};
        if(ioctl(d.fd,EVIOCGNAME(sizeof(d.name)),d.name)<0 || ioctl(d.fd,EVIOCGBIT(EV_KEY,sizeof(d.keys)),d.keys)<0) {close(d.fd);continue;}
        int buttons=!strcmp(d.name,"gpio-keys")||!strcmp(d.name,"gpio_keys")||!strcmp(d.name,"s2mpu06-pwrkey");
        int has_touch_button=bit(d.keys,BTN_TOUCH);
        if(!buttons)memset(d.keys,0,sizeof(d.keys));
        ioctl(d.fd,EVIOCGPROP(sizeof(props)),props);ioctl(d.fd,EVIOCGBIT(EV_ABS,sizeof(abs)),abs);
        int mt=bit(abs,ABS_MT_POSITION_X)&&bit(abs,ABS_MT_POSITION_Y)&&bit(abs,ABS_MT_TRACKING_ID)&&bit(abs,ABS_MT_SLOT);
        d.single=bit(abs,ABS_X)&&bit(abs,ABS_Y)&&has_touch_button;
        /* Capabilities, not the driver's marketing string, identify direct touch. */
        if(bit(props,INPUT_PROP_DIRECT) && (mt||d.single)) {
            d.direct=1;d.single=!mt;
            struct input_absinfo slot={.minimum=0,.maximum=0};
            if(!d.single && ioctl(d.fd,EVIOCGABS(ABS_MT_SLOT),&slot)<0) {close(d.fd);continue;}
            if(slot.minimum!=0 || slot.maximum<0 || slot.maximum>=SLOTS) {close(d.fd);continue;}
            d.slots=slot.maximum+1;
            if(ioctl(d.fd,EVIOCGABS(d.single?ABS_X:ABS_MT_POSITION_X),&d.ax)<0 || ioctl(d.fd,EVIOCGABS(d.single?ABS_Y:ABS_MT_POSITION_Y),&d.ay)<0 || d.ax.maximum<=d.ax.minimum || d.ay.maximum<=d.ay.minimum) {close(d.fd);continue;}
        }
        if(!buttons && !d.direct) {close(d.fd);continue;}
        contacts_clear(&d);snprintf(d.path,sizeof(d.path),"%s",g.gl_pathv[n]);
        int clock=CLOCK_MONOTONIC;d.mono=ioctl(d.fd,EVIOCSCLOCKID,&clock)==0;
        if(snapshot(m,&d)<0) {close(d.fd);continue;}
        for(unsigned k=0;k<4;k++)m->available[k]|=bit(d.keys,codes[k]);
        m->touch_present+=d.direct;m->dev[m->ndev++]=d;
        emit(m,"INPUT ready %.40s slots=%d",d.name,d.slots);
    }
    globfree(&g);
}
static void ppm(const char *path)
{
    FILE *f=fopen(path,"wb");assert(f);fprintf(f,"P6\n%d %d\n255\n",W,H);
    for(int i=0;i<W*H;i++){unsigned char p[]={canvas[i]>>16,canvas[i]>>8,canvas[i]};assert(fwrite(p,1,3,f)==3);}assert(!fclose(f));
}
static int self_test(const char *directory)
{
    struct model *m=calloc(1,sizeof(*m));assert(m);m->ndev=1;
    struct device *d=&m->dev[0];d->fd=-1;d->direct=1;d->slots=2;d->ax.maximum=719;d->ay.maximum=1279;contacts_clear(d);
    d->keys[KEY_VOLUMEUP/NBIT]|=1UL<<(KEY_VOLUMEUP%NBIT);
    struct input_event e={.type=EV_KEY,.code=KEY_VOLUMEUP,.value=1};assert(!feed(m,d,&e));assert(m->press[0]==1);
    assert(!feed(m,d,&e));assert(m->press[0]==1);e.value=2;assert(!feed(m,d,&e));assert(m->repeats[0]==1);e.value=0;assert(!feed(m,d,&e));assert(m->release[0]==1);
    e=(struct input_event){.type=EV_SYN,.code=SYN_DROPPED};assert(!feed(m,d,&e));
    e=(struct input_event){.type=EV_KEY,.code=KEY_VOLUMEUP,.value=1};assert(!feed(m,d,&e));assert(m->press[0]==1);
    e=(struct input_event){.type=EV_SYN,.code=SYN_REPORT};assert(!feed(m,d,&e));assert(!d->lost && m->press[0]==1);
    e=(struct input_event){.type=EV_ABS,.code=ABS_MT_TRACKING_ID,.value=5};assert(!feed(m,d,&e));
    e=(struct input_event){.type=EV_ABS,.code=ABS_MT_POSITION_X,.value=300};assert(!feed(m,d,&e));
    e=(struct input_event){.type=EV_ABS,.code=ABS_MT_POSITION_Y,.value=600};assert(!feed(m,d,&e));
    e=(struct input_event){.type=EV_ABS,.code=ABS_MT_SLOT,.value=1};assert(!feed(m,d,&e));
    e=(struct input_event){.type=EV_ABS,.code=ABS_MT_TRACKING_ID,.value=6};assert(!feed(m,d,&e));
    e=(struct input_event){.type=EV_SYN,.code=SYN_REPORT};assert(!feed(m,d,&e));assert(m->contacts==2);
    e=(struct input_event){.type=EV_ABS,.code=ABS_MT_SLOT,.value=SLOTS};assert(feed(m,d,&e)<0);
    assert(scale(719,&d->ax,W)==719 && scale(-1,&d->ax,W)==0 && scale(9999,&d->ax,W)==719);
    m->available[0]=m->available[1]=m->state[0]=m->state[1]=1;navigate(m,100);navigate(m,1100);assert(m->page==1);navigate(m,2200);assert(m->page==1);m->state[0]=0;navigate(m,2300);assert(!m->combo_latched);
    free(m);m=calloc(1,sizeof(*m));assert(m);m->preview=1;
    snprintf(m->cpu,sizeof(m->cpu),"Waiting for live CPU data");snprintf(m->ram,sizeof(m->ram),"Waiting for live memory data");snprintf(m->usb,sizeof(m->usb),"Waiting for live USB service");
    if(directory)for(int p=0;p<5;p++){char path[512];m->page=p;render(m);snprintf(path,sizeof(path),"%s/%s.ppm",directory,pages[p]);ppm(path);}
    free(m);puts("LAB_SELF_TEST=PASS key_edges/repeat/drop/resync/MTslots/ranges/render; synthetic only");return 0;
}
int main(int argc,char **argv)
{
    if(argc==2 && !strcmp(argv[1],"--probe-framebuffer")) {
        int fd=open("/dev/fb0",O_RDONLY|O_CLOEXEC);struct fb_var_screeninfo v;struct fb_fix_screeninfo f;
        if(fd<0 || ioctl(fd,FBIOGET_VSCREENINFO,&v)<0 || ioctl(fd,FBIOGET_FSCREENINFO,&f)<0){perror("LAB fbdev probe");return 1;}
        printf("FBDEV_READY x=%u y=%u bpp=%u stride=%u bytes=%u visual=%u rgba=%u/%u,%u/%u,%u/%u,%u/%u\n",v.xres,v.yres,v.bits_per_pixel,f.line_length,f.smem_len,f.visual,v.red.offset,v.red.length,v.green.offset,v.green.length,v.blue.offset,v.blue.length,v.transp.offset,v.transp.length);close(fd);return 0;
    }
    if(argc==2 && !strcmp(argv[1],"--restore-console")) { int tty=open("/dev/tty0",O_RDWR|O_CLOEXEC);if(tty<0)return 1;int rc=ioctl(tty,KDSETMODE,KD_TEXT);close(tty);return rc<0?1:0; }
    if(argc>=2 && !strcmp(argv[1],"--self-test"))return self_test(argc==3?argv[2]:NULL);
    if(argc==3 && !strcmp(argv[1],"--page")) {
        int p;for(p=0;p<5;p++)if(!strcasecmp(argv[2],pages[p]))break;if(p==5)return 2;
        FILE *f=fopen("/run/validloader-lab/page","w");if(!f){perror("lab control");return 1;}fprintf(f,"%s\n",pages[p]);return fclose(f)?1:0;
    }
    if(argc!=1)return 2;
    struct model *m=calloc(1,sizeof(*m));if(!m)return 1;
    mkdir("/run/validloader-lab",0700);m->events=fopen("/run/validloader-lab/events.log","a");
    if(!m->events){perror("lab events");free(m);return 1;}
    int fb=open("/dev/fb0",O_RDWR|O_CLOEXEC);struct fb_var_screeninfo v;struct fb_fix_screeninfo f;
    if(fb<0 || ioctl(fb,FBIOGET_VSCREENINFO,&v)<0 || ioctl(fb,FBIOGET_FSCREENINFO,&f)<0){perror("lab fb");return 1;}
    if(f.type!=FB_TYPE_PACKED_PIXELS || f.visual!=FB_VISUAL_TRUECOLOR || v.xres!=W || v.yres!=H || v.bits_per_pixel!=32 || v.xoffset || v.yoffset || v.red.length!=8 || v.green.length!=8 || v.blue.length!=8 || v.red.msb_right || v.green.msb_right || v.blue.msb_right || v.red.offset>24 || v.green.offset>24 || v.blue.offset>24 || v.red.offset%8 || v.green.offset%8 || v.blue.offset%8 || v.red.offset==v.green.offset || v.red.offset==v.blue.offset || v.green.offset==v.blue.offset || (v.transp.length && (v.transp.length!=8 || v.transp.offset>24 || v.transp.offset%8 || v.transp.offset==v.red.offset || v.transp.offset==v.green.offset || v.transp.offset==v.blue.offset)) || f.line_length%4 || f.line_length<W*4 || f.smem_len<(uint64_t)f.line_length*H){fputs("LAB: unsupported framebuffer layout; retaining console\n",stderr);return 1;}
    uint8_t *pixels=mmap(NULL,f.smem_len,PROT_READ|PROT_WRITE,MAP_SHARED,fb,0);if(pixels==MAP_FAILED){perror("lab mmap");return 1;}
    int tty=open("/dev/tty0",O_RDWR|O_CLOEXEC);int old_mode=KD_TEXT;
    if(tty<0 || ioctl(tty,KDGETMODE,&old_mode)<0 || ioctl(tty,KDSETMODE,KD_GRAPHICS)<0){perror("lab console ownership");return 1;}
    struct sigaction sa={.sa_handler=stop};sigemptyset(&sa.sa_mask);sigaction(SIGINT,&sa,NULL);sigaction(SIGTERM,&sa,NULL);sigaction(SIGHUP,&sa,NULL);
    int kmsg=open("/dev/kmsg",O_RDONLY|O_NONBLOCK|O_CLOEXEC);if(kmsg>=0)lseek(kmsg,0,SEEK_END);
    emit(m,"LAB started; no grabs or power actions");time_t last=0;
    while(!stopped) {
        time_t now=time(NULL);if(now!=last){refresh(m);discover(m);last=now;}
        struct pollfd p[DEVICES+1];int n=m->ndev;
        for(int i=0;i<n;i++)p[i]=(struct pollfd){m->dev[i].fd,POLLIN,0};p[n]=(struct pollfd){kmsg,POLLIN,0};
        int rc=poll(p,(nfds_t)n+1,100);if(rc<0 && errno!=EINTR)break;
        for(int i=0;i<n;i++)if(p[i].revents) {
            struct input_event events[32];ssize_t bytes=read(p[i].fd,events,sizeof(events));
            if(bytes<0 && (errno==EINTR || errno==EAGAIN))continue;
            int bad=bytes<=0 || (size_t)bytes%sizeof(events[0]);
            for(size_t j=0;!bad && j<(size_t)bytes/sizeof(events[0]);j++)bad=feed(m,&m->dev[i],&events[j])<0;
            if(bad){emit(m,"INPUT disconnected: %.35s",m->dev[i].name);close(m->dev[i].fd);m->dev[i].fd=-1;}
        }
        if(kmsg>=0 && (p[n].revents&POLLIN)){char buf[1024];ssize_t z=read(kmsg,buf,sizeof(buf)-1);if(z>0){buf[z]=0;char *msg=strchr(buf,';');if(msg && (strstr(msg,"vol+")||strstr(msg,"vol-")||strstr(msg,"home_button")||strstr(msg,"power_button")||strstr(msg,"USB_SSH_")))emit(m,"KERNEL %.67s",msg+1);}}
        struct timespec tick;clock_gettime(CLOCK_MONOTONIC,&tick);navigate(m,(int64_t)tick.tv_sec*1000+tick.tv_nsec/1000000);
        if(m->dirty){render(m);for(unsigned y=0;y<H;y++){uint32_t *dst=(uint32_t*)(pixels+y*f.line_length);for(unsigned x=0;x<W;x++){uint32_t c=canvas[y*W+x];dst[x]=((c>>16)&255)<<v.red.offset|((c>>8)&255)<<v.green.offset|(c&255)<<v.blue.offset|(v.transp.length?255U<<v.transp.offset:0);}}m->dirty=0;}
    }
    ioctl(tty,KDSETMODE,old_mode);close(tty);munmap(pixels,f.smem_len);close(fb);if(kmsg>=0)close(kmsg);
    for(int i=0;i<m->ndev;i++)if(m->dev[i].fd>=0)close(m->dev[i].fd);
    emit(m,"LAB stopped; console restored");fclose(m->events);free(m);return 0;
}
