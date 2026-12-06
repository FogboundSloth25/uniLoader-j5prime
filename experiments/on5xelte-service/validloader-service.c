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
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <lib/video/centered-splash.h>

#define WIDTH 720
#define HEIGHT 1280
#define MAX_INPUTS 8
#define BITS_PER_WORD (8U * sizeof(unsigned long))
#define BIT_WORDS(n) (((n) + BITS_PER_WORD) / BITS_PER_WORD)
static const unsigned key_code[] = {KEY_VOLUMEUP, KEY_VOLUMEDOWN, KEY_POWER, KEY_HOMEPAGE};
static const char *const key_name[] = {"vol+", "vol-", "power_button", "home_button"};
enum screen { SPLASH, MENU, LAB, FLASH_WAIT, FLASH_PROGRESS, FLASH_ERROR, FLASH_DONE };
enum request { NONE, BOOT, FLASH, PFM, DIAGNOSTICS };
struct state {
    enum screen screen;
    int selected, dirty, held[4], suppress[4], armed[4];
    int64_t last_edge[4];
    char reason[160];
    int progress;
};
struct input { int fd, dropped; char path[64]; unsigned long keys[BIT_WORDS(KEY_MAX)]; };
static uint32_t canvas[WIDTH * HEIGHT];
static volatile sig_atomic_t stopped;
static int64_t service_started, first_menu_ready = -1;
static unsigned discovered_keys;
static void stop(int signal) { (void)signal; stopped = 1; }
static int64_t milliseconds(void)
{
    struct timespec t; if (clock_gettime(CLOCK_MONOTONIC, &t)) return 0;
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
static int has_bit(const unsigned long *bits, unsigned code)
{ return !!(bits[code / BITS_PER_WORD] & (1UL << (code % BITS_PER_WORD))); }
static void message(struct state *s, const char *text)
{ snprintf(s->reason, sizeof(s->reason), "%s", text); s->dirty = 1; }
static void open_menu(struct state *s, const char *reason)
{ s->screen = MENU; s->selected = 1; message(s, reason); }
static void key_snapshot(struct state *s, unsigned k, int value)
{
    /* Initial state and SYN_DROPPED recovery are not input edges. */
    s->held[k] = value; s->suppress[k] = value; s->armed[k] = 0;
    if (value && s->screen == SPLASH)
        open_menu(s, "Volume Up held during startup");
}
static enum request key_event(struct state *s, unsigned k, int value, int64_t now)
{
    if (k >= 4 || (value != 0 && value != 1)) return NONE;
    if (s->held[k] == value) return NONE;
    s->held[k] = value;
    if (s->suppress[k]) { if (!value) s->suppress[k] = 0; return NONE; }
    if (s->last_edge[k] && now - s->last_edge[k] < 35) {
        s->armed[k] = 0; return NONE;
    }
    s->last_edge[k] = now;
    if (value) {
        s->armed[k] = 1;
        if (s->screen == SPLASH) open_menu(s, "Button pressed during startup");
        else if (s->screen == MENU && k < 2 && !s->held[1-k]) {
            s->selected = (s->selected + (k == 0 ? 2 : 1)) % 3;
            s->dirty = 1;
        }
        return NONE;
    }
    if (!s->armed[k]) return NONE;
    s->armed[k] = 0;
    if (s->screen == LAB) return k == 3 ? DIAGNOSTICS : NONE;
    if (s->screen == FLASH_WAIT || s->screen == FLASH_ERROR || s->screen == FLASH_DONE) return k == 3 ? DIAGNOSTICS : NONE;
    if (s->screen != MENU) return NONE;
    if (k == 3) return DIAGNOSTICS;
    if (k == 2 && !s->held[0] && !s->held[1])
        return s->selected == 0 ? BOOT : s->selected == 1 ? FLASH : PFM;
    return NONE;
}
static void pixel(void *unused, int x, int y, uint32_t color)
{
    (void)unused;
    assert(x >= 0 && x < WIDTH && y >= 0 && y < HEIGHT);
    canvas[y * WIDTH + x] = color;
}
static void rectangle(int x, int y, int w, int h, uint32_t color)
{
    for (int j = y; j < y + h; j++) for (int i = x; i < x + w; i++)
        if (i >= 0 && j >= 0 && i < WIDTH && j < HEIGHT) canvas[j * WIDTH + i] = color;
}
static void text(int x, int y, int scale, uint32_t color, const char *value)
{
    for (unsigned n = 0; value[n]; n++) {
        unsigned char c = (unsigned char)value[n]; if (c < 32 || c > 126) c = '?';
        for (int row = 0; row < FONTH; row++) for (int col = 0; col < FONTW; col++)
            if (letters[font_index((char)c)][row] & (0x80U >> col))
                rectangle(x + ((int)n * FONTW + col) * scale, y + row * scale,
                          scale, scale, color);
    }
}
static void centered_text(int y, int scale, uint32_t color, const char *value)
{ text((WIDTH - (int)strlen(value) * FONTW * scale) / 2, y, scale, color, value); }
static void render(struct state *s)
{
    if (s->screen == SPLASH) { assert(!validloader_splash_render(NULL, pixel, WIDTH, HEIGHT)); return; }
    rectangle(0, 0, WIDTH, HEIGHT, 0xff000000);
    if (s->screen == FLASH_WAIT) {
        centered_text(624, 2, 0xffffffff, "Flash Mode, waiting..."); return;
    }
    if (s->screen == FLASH_PROGRESS || s->screen == FLASH_DONE) {
        centered_text(310, 3, 0xffffffff, "validloader");
        rectangle(100, 635, 520, 10, 0xff303034);
        rectangle(100, 635, 520 * s->progress / 1000, 10, 0xfff5f5f7);
        if(s->screen==FLASH_DONE) {
            centered_text(1020, 2, 0xfff5f5f7, "Flash complete.");
            centered_text(1064, 2, 0xfff5f5f7, "You may disconnect your device.");
        } else centered_text(1040, 2, 0xfff5f5f7, "Flashing... DO NOT DISCONNECT YOUR DEVICE.");
        return;
    }
    if (s->screen == FLASH_ERROR) {
        centered_text(540, 2, 0xffffffff, "Flash Mode");
        for(size_t at=0;at<strlen(s->reason);at+=40) {
            char line[41];snprintf(line,sizeof(line),"%.40s",s->reason+at);
            centered_text(620+(int)(at/40)*40,2,0xffffffff,line);
        }
        return;
    }
    centered_text(248, 3, 0xffffffff, "validloader");
    static const char *const choices[] = {"Boot", "Flash", "PFM"};
    for (int n = 0; n < 3; n++) {
        int y = 430 + n * 130;
        if (n == s->selected) rectangle(88, y - 20, 544, 88, 0xff252525);
        centered_text(y, 2, n == s->selected ? 0xffffffff : 0xff999999, choices[n]);
    }
    centered_text(924, 1, 0xffaaaaaa, "Volume Up / Down: select");
    centered_text(962, 1, 0xffaaaaaa, "Power: confirm   Home: diagnostics");
    /* Fixed-width wrapping; diagnostic reasons never become format strings. */
    size_t length = strlen(s->reason);
    for (size_t at = 0; at < length; at += 64) {
        char line[65]; snprintf(line, sizeof(line), "%.64s", s->reason + at);
        centered_text(1040 + (int)(at / 64) * 24, 1, 0xffcccccc, line);
    }
}
static int snapshot(struct state *s, struct input *input)
{
    unsigned long held[BIT_WORDS(KEY_MAX)] = {0};
    if (ioctl(input->fd, EVIOCGKEY(sizeof(held)), held) < 0) return -1;
    for (unsigned k = 0; k < 4; k++) if (has_bit(input->keys, key_code[k]))
        key_snapshot(s, k, has_bit(held, key_code[k]));
    return 0;
}
static void discover(struct state *s, struct input inputs[], int *count)
{
    for (int n = 0; n < *count;) {
        if (inputs[n].fd < 0) { memmove(&inputs[n], &inputs[n+1], (size_t)(*count-n-1)*sizeof(inputs[0])); (*count)--; }
        else n++;
    }
    glob_t g = {0}; if (glob("/dev/input/event*", 0, NULL, &g)) return;
    for (size_t n = 0; n < g.gl_pathc && *count < MAX_INPUTS; n++) {
        int exists = 0; for (int k = 0; k < *count; k++) exists |= !strcmp(inputs[k].path, g.gl_pathv[n]);
        if (exists) continue;
        struct input input = {.fd = open(g.gl_pathv[n], O_RDONLY | O_NONBLOCK | O_CLOEXEC)};
        if (input.fd < 0) continue;
        char name[128] = {0};
        if (ioctl(input.fd, EVIOCGNAME(sizeof(name)), name) < 0 ||
            (strcmp(name, "gpio-keys") && strcmp(name, "gpio_keys") && strcmp(name, "s2mpu06-pwrkey")) ||
            ioctl(input.fd, EVIOCGBIT(EV_KEY, sizeof(input.keys)), input.keys) < 0) {
            close(input.fd); continue;
        }
        snprintf(input.path, sizeof(input.path), "%s", g.gl_pathv[n]);
        if (snapshot(s, &input)) { close(input.fd); continue; }
        inputs[(*count)++] = input;
        for (unsigned k = 0; k < 4; k++)
            if (has_bit(input.keys, key_code[k])) { discovered_keys |= 1U << k; s->dirty = 1; }
    }
    globfree(&g);
}
static void log_key(FILE **logp, unsigned k, int value)
{
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    FILE *log = *logp;
    if (!log) return;
    if (ftell(log) >= 1048576) {
        fclose(log);
        rename("/run/validloader/service-events.log", "/run/validloader/service-events.previous.log");
        *logp = log = fopen("/run/validloader/service-events.log", "w");
        if (!log) return;
    }
    fprintf(log, "[%lld.%07ld] %s = %d\n", (long long)t.tv_sec, t.tv_nsec / 100, key_name[k], value);
    fflush(log);
}
static void publish(const struct state *s, pid_t child)
{
    const char *temporary = "/run/validloader/service-status.tmp";
    FILE *f = fopen(temporary, "w"); if (!f) return;
    fprintf(f, "state=%s\nselection=%s\nlab_pid=%ld\nreason=%s\n",
            s->screen == SPLASH ? "splash" : s->screen == LAB ? "service" : s->screen == FLASH_WAIT ? "flash" : s->screen == FLASH_PROGRESS ? "flashing" : s->screen == FLASH_ERROR ? "flash-error" : "menu",
            s->selected == 0 ? "Boot" : s->selected == 1 ? "Flash" : "PFM", (long)child, s->reason);
    fprintf(f, "service_started_ms=%lld\nfirst_menu_ready_ms=%lld\ninput_capabilities_mask=0x%x\n",
            (long long)service_started, (long long)first_menu_ready, discovered_keys);
    if (fclose(f)) { unlink(temporary); return; }
    rename(temporary, "/run/validloader/service-status");
}
static void local_request(const char *command)
{
    int fd=open("/run/validloader/local-request.new",O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC|O_NOFOLLOW,0600);
    if(fd<0)return;
    size_t length=strlen(command);
    int good=write(fd,command,length)==(ssize_t)length && write(fd,"\n",1)==1;
    close(fd);
    if(good)rename("/run/validloader/local-request.new","/run/validloader/local-request");
}
static int usb_connected(void)
{
    glob_t g={0};int connected=0;
    if(!glob("/sys/class/udc/*/state",0,NULL,&g))for(size_t n=0;n<g.gl_pathc;n++) {
        FILE *f=fopen(g.gl_pathv[n],"r");char value[64]={0};
        if(f){if(fgets(value,sizeof(value),f) && strncmp(value,"not attached",12))connected=1;fclose(f);}
    }
    globfree(&g);return connected;
}
static void control_state(struct state *s)
{
    FILE *f=fopen("/run/validloader/ui-state","r");if(!f)return;
    char line[192],mode[32]={0},error[160]={0};int progress=0;
    while(fgets(line,sizeof(line),f)) {
        if(!strncmp(line,"mode=",5)){snprintf(mode,sizeof(mode),"%.31s",line+5);mode[strcspn(mode,"\n")]=0;}
        if(!strncmp(line,"progress=",9))progress=atoi(line+9);
        if(!strncmp(line,"error=",6)){snprintf(error,sizeof(error),"%.159s",line+6);error[strcspn(error,"\n")]=0;}
    }
    fclose(f);enum screen target=s->screen;
    if(!strcmp(mode,"flash"))target=FLASH_WAIT;
    else if(!strcmp(mode,"receiving") || !strcmp(mode,"verifying"))target=FLASH_PROGRESS;
    else if(!strcmp(mode,"done"))target=FLASH_DONE;
    else if(!strcmp(mode,"flash-error"))target=FLASH_ERROR;
    if(progress<0)progress=0;
    if(progress>1000)progress=1000;
    if(target!=s->screen || progress!=s->progress || (target==FLASH_ERROR && strcmp(error,s->reason))){
        s->screen=target;s->progress=progress;s->dirty=1;
        if(target==FLASH_ERROR)snprintf(s->reason,sizeof(s->reason),"%s",error);
    }
}
static void save_ppm(const char *directory, const char *name)
{
    char path[1024]; assert(snprintf(path, sizeof(path), "%s/%s.ppm", directory, name) < (int)sizeof(path));
    FILE *f = fopen(path, "wb"); assert(f); fprintf(f, "P6\n%d %d\n255\n", WIDTH, HEIGHT);
    for (int p = 0; p < WIDTH * HEIGHT; p++) {
        unsigned char rgb[] = {canvas[p] >> 16, canvas[p] >> 8, canvas[p]};
        assert(fwrite(rgb, 1, 3, f) == 3);
    }
    assert(!fclose(f));
}
static int self_test(const char *directory)
{
    struct state s = {0}; struct validloader_splash_box b;
    assert(!validloader_splash_layout(WIDTH, HEIGHT, &b));
    assert(b.width == 264 && b.height == 48 && b.x == 228 && b.y == 616);
    assert(validloader_splash_layout(-1, HEIGHT, &b) < 0);
    assert(validloader_splash_layout(WIDTH, 8193, &b) < 0);
    assert(validloader_splash_layout(87, 16, &b) < 0);
    assert(validloader_splash_render(NULL, NULL, WIDTH, HEIGHT) < 0);
    render(&s);
    for (int y = 0; y < HEIGHT; y++) for (int x = 0; x < WIDTH; x++) {
        uint32_t expected = 0xff000000;
        if (x >= b.x && x < b.x+b.width && y >= b.y && y < b.y+b.height) {
            int dx=(x-b.x)/b.scale, dy=(y-b.y)/b.scale;
            if (letters[font_index(VALIDLOADER_SPLASH_TEXT[dx/FONTW])][dy] & (0x80U>>(dx%FONTW))) expected=0xffffffff;
        }
        assert(canvas[y*WIDTH+x] == expected);
    }
    if (directory) save_ppm(directory, "splash");
    key_snapshot(&s, 0, 1); assert(s.screen == MENU && s.selected == 1);
    assert(key_event(&s, 0, 0, 100) == NONE && s.selected == 1);
    assert(key_event(&s, 1, 1, 200) == NONE && s.selected == 2);
    assert(key_event(&s, 1, 2, 300) == NONE && s.selected == 2);
    assert(key_event(&s, 1, 1, 400) == NONE && s.selected == 2);
    assert(key_event(&s, 1, 0, 500) == NONE);
    assert(key_event(&s, 2, 1, 600) == NONE);
    assert(key_event(&s, 2, 0, 700) == PFM);
    key_snapshot(&s, 2, 1); assert(key_event(&s, 2, 0, 800) == NONE);
    assert(key_event(&s, 2, 1, 900) == NONE);
    key_snapshot(&s, 2, 0); assert(key_event(&s, 2, 0, 1000) == NONE);
    assert(key_event(&s, 3, 1, 1100) == NONE && key_event(&s, 3, 0, 1200) == DIAGNOSTICS);
    assert(key_event(&s, 2, 1, 1300) == NONE && key_event(&s, 2, 0, 1310) == NONE);
    assert(key_event(&s, 99, 1, 1400) == NONE);
    open_menu(&s, "No verified Nura boot target configured"); render(&s);
    if (directory) save_ppm(directory, "menu");
    s.screen=FLASH_WAIT;render(&s);if(directory)save_ppm(directory,"flash-waiting");
    s.screen=FLASH_PROGRESS;s.progress=600;render(&s);
    assert(canvas[639*WIDTH+200]==0xfff5f5f7 && canvas[639*WIDTH+600]==0xff303034);
    if(directory)save_ppm(directory,"flash-progress");
    s.screen=FLASH_DONE;s.progress=1000;render(&s);if(directory)save_ppm(directory,"flash-done");
    s.screen=FLASH_ERROR;snprintf(s.reason,sizeof(s.reason),"Boot failed. Please flash Nura again.");
    render(&s);if(directory)save_ppm(directory,"flash-error");
    puts("SERVICE_SELF_TEST=PASS centered pixels/key edges/held startup/repeat/drop/debounce/menu; synthetic only");
    return 0;
}
int main(int argc, char **argv)
{
    if (argc >= 2 && !strcmp(argv[1], "--self-test")) return self_test(argc == 3 ? argv[2] : NULL);
    if (argc != 1) return 2;
    int fb = open("/dev/fb0", O_RDWR | O_CLOEXEC);
    struct fb_var_screeninfo v; struct fb_fix_screeninfo f;
    if (fb < 0 || ioctl(fb, FBIOGET_VSCREENINFO, &v) || ioctl(fb, FBIOGET_FSCREENINFO, &f)) { perror("service fbdev"); return 1; }
    if (f.type != FB_TYPE_PACKED_PIXELS || f.visual != FB_VISUAL_TRUECOLOR || v.xres != WIDTH || v.yres != HEIGHT ||
        v.bits_per_pixel != 32 || v.xoffset || v.yoffset || v.red.length != 8 || v.green.length != 8 || v.blue.length != 8 ||
        v.red.msb_right || v.green.msb_right || v.blue.msb_right || v.red.offset > 24 || v.green.offset > 24 || v.blue.offset > 24 ||
        v.red.offset%8 || v.green.offset%8 || v.blue.offset%8 || v.red.offset==v.green.offset || v.red.offset==v.blue.offset || v.green.offset==v.blue.offset ||
        (v.transp.length && (v.transp.length != 8 || v.transp.offset>24 || v.transp.offset%8 || v.transp.offset==v.red.offset || v.transp.offset==v.green.offset || v.transp.offset==v.blue.offset)) ||
        f.line_length%4 || f.line_length<WIDTH*4 || f.smem_len<(uint64_t)f.line_length*HEIGHT) { fputs("service unsupported framebuffer\n", stderr); return 1; }
    uint8_t *pixels = mmap(NULL, f.smem_len, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
    if (pixels == MAP_FAILED) { perror("service mmap"); return 1; }
    int tty=open("/dev/tty0", O_RDWR | O_CLOEXEC), old_mode=KD_TEXT;
    if (tty>=0 && (ioctl(tty,KDGETMODE,&old_mode)<0 || ioctl(tty,KDSETMODE,KD_GRAPHICS)<0)) { perror("service VT ownership"); return 1; }
    struct sigaction sa={.sa_handler=stop};sigemptyset(&sa.sa_mask);
    sigaction(SIGINT,&sa,NULL);sigaction(SIGTERM,&sa,NULL);sigaction(SIGHUP,&sa,NULL);
    struct input inputs[MAX_INPUTS]={0}; int count=0; pid_t child=0;
    int autoboot_sent=0,bypass_latched=0,child_exit_menu=1;
    int64_t boot_window=-1;
    struct state s={.screen=SPLASH,.dirty=1};
    FILE *events=fopen("/run/validloader/service-events.log", "a");
    service_started=milliseconds();
    int64_t scanned=-250;
    while (!stopped) {
        int64_t now=milliseconds();
        if (now-scanned>=250) { discover(&s,inputs,&count);scanned=now; }
        control_state(&s);
        if(s.screen==SPLASH && !autoboot_sent && access("/run/validloader/control-ready",F_OK)==0) {
            FILE *ready=fopen("/run/validloader/control-ready","r");char value[32]={0};
            if(ready){if(!fgets(value,sizeof(value),ready))value[0]=0;fclose(ready);}
            if(boot_window<0)boot_window=now;
            if(usb_connected() && strcmp(value,"boot-once\n")) {open_menu(&s,"USB connected");local_request("menu");}
            else if(now-boot_window>=3000) {local_request("autoboot");autoboot_sent=1;}
        }
        if(s.held[0] && s.held[1] && !bypass_latched) {
            FILE *token=fopen("/run/validloader/signature-bypass-armed","w");
            if(token){fprintf(token,"%.3f\n",milliseconds()/1000.0);fclose(token);}
            bypass_latched=1;
        }
        if(!s.held[0] && !s.held[1])bypass_latched=0;
        FILE *mode_file=fopen("/run/validloader/mode-request","r");
        if(mode_file) {
            char mode[24]={0};if(!fgets(mode,sizeof(mode),mode_file))mode[0]=0;fclose(mode_file);unlink("/run/validloader/mode-request");
            if(!strcmp(mode,"pfm\n")) {child_exit_menu=1;FILE *request=fopen("/run/validloader/pfm-request","w");if(request)fclose(request);}
            else if(!strcmp(mode,"menu\n") || !strcmp(mode,"flash\n") || !strcmp(mode,"boot\n")) {
                child_exit_menu=!strcmp(mode,"menu\n");
                if(child>0 && access("/run/validloader/pfm-busy",F_OK)!=0)kill(child,SIGTERM);
                if(!strcmp(mode,"menu\n"))open_menu(&s,"USB mode control ready");
                else {s.screen=!strcmp(mode,"flash\n")?FLASH_WAIT:SPLASH;s.dirty=1;}
                if(!strcmp(mode,"boot\n"))autoboot_sent=1;
            }
        }
        if(access("/run/validloader/kexec-ready",F_OK)==0) {
            unlink("/run/validloader/kexec-ready");
            if(child>0){kill(child,SIGTERM);waitpid(child,NULL,0);child=0;}
            pid_t execute=fork();if(!execute){execl("/usr/sbin/kexec","kexec","-e",(char*)NULL);_exit(127);}
            if(execute>0)waitpid(execute,NULL,0);
            local_request("handoff-failed");
            snprintf(s.reason,sizeof(s.reason),"Boot failed. Please flash Nura again.");
            s.screen=FLASH_ERROR;s.dirty=1;
        }
        /* Root-only RAM request permits unattended deployment over the already
         * authenticated SSH channel. It only enters PFM; storage stays locked. */
        if(child==0 && access("/run/validloader/pfm-request",F_OK)==0) {
            unlink("/run/validloader/pfm-request");
            if(access("/etc/validloader-pfm/device.json",R_OK)==0) {
                memset(pixels,0,(size_t)f.line_length*HEIGHT);
                child=fork();
                if(!child) {execl("/usr/sbin/validloader-pfm-mode","validloader-pfm-mode",(char*)NULL);_exit(127);}
                if(child>0) {s.screen=LAB;publish(&s,child);}
                else {child=0;message(&s,"Unable to start PFM");}
            } else message(&s,"PFM has not been provisioned");
        }
        if (child>0) {
            int status;pid_t ended=waitpid(child,&status,WNOHANG);
            if(ended==child) {
                child=0;
                if(child_exit_menu){local_request("menu");open_menu(&s,"Service mode closed; choose a boot mode");}
            }
        }
        if (s.dirty && s.screen!=LAB) {
            render(&s);
            for(unsigned y=0;y<HEIGHT;y++) {
                uint32_t *dst=(uint32_t*)(pixels+y*f.line_length);
                for(unsigned x=0;x<WIDTH;x++) {
                    uint32_t c=canvas[y*WIDTH+x];
                    dst[x]=((c>>16)&255)<<v.red.offset|((c>>8)&255)<<v.green.offset|(c&255)<<v.blue.offset|(v.transp.length?255U<<v.transp.offset:0);
                }
            }
            if (s.screen == MENU && first_menu_ready < 0) first_menu_ready = milliseconds();
            publish(&s,child);s.dirty=0;
        }
        struct pollfd p[MAX_INPUTS];for(int n=0;n<count;n++)p[n]=(struct pollfd){inputs[n].fd,POLLIN,0};
        int rc=poll(p,(nfds_t)count,16);if(rc<0 && errno!=EINTR)break;
        for(int n=0;n<count;n++)if(p[n].revents) {
            struct input_event e[16];ssize_t bytes=read(inputs[n].fd,e,sizeof(e));
            if(bytes<0 && (errno==EAGAIN || errno==EINTR))continue;
            if(bytes<=0 || (size_t)bytes%sizeof(e[0])) { close(inputs[n].fd);inputs[n].fd=-1;continue; }
            for(size_t at=0;at<(size_t)bytes/sizeof(e[0]);at++) {
                if(e[at].type==EV_SYN && e[at].code==SYN_DROPPED) { inputs[n].dropped=1;continue; }
                if(inputs[n].dropped) {
                    if(e[at].type==EV_SYN && e[at].code==SYN_REPORT && !snapshot(&s,&inputs[n]))inputs[n].dropped=0;
                    continue;
                }
                if(e[at].type!=EV_KEY)continue;
                for(unsigned k=0;k<4;k++)if(e[at].code==key_code[k] && has_bit(inputs[n].keys,key_code[k])) {
                    log_key(&events,k,e[at].value);
                    enum request request=key_event(&s,k,e[at].value,milliseconds());
                    if(request==DIAGNOSTICS && child>0) { if(access("/run/validloader/pfm-busy",F_OK)!=0)kill(child,SIGTERM); }
                    else if(request==DIAGNOSTICS && (s.screen==FLASH_WAIT || s.screen==FLASH_ERROR || s.screen==FLASH_DONE))local_request("menu");
                    else if(request==DIAGNOSTICS) {
                        child=fork();
                        if(!child) { execl("/usr/sbin/validloader-lab","validloader-lab",(char*)NULL);_exit(127); }
                        if(child>0) { s.screen=LAB;publish(&s,child); }
                        else {child=0;message(&s,"Unable to start diagnostics");}
                    } else if(request==BOOT)local_request("boot");
                    else if(request==FLASH)local_request("flash");
                    else if(request==PFM && child==0)local_request("pfm");
                }
            }
        }
    }
    if(child>0) {kill(child,SIGTERM);waitpid(child,NULL,0);}
    for(int n=0;n<count;n++)if(inputs[n].fd>=0)close(inputs[n].fd);
    if(events)fclose(events);
    if(tty>=0) {ioctl(tty,KDSETMODE,old_mode);close(tty);}
    munmap(pixels,f.smem_len);close(fb);return 0;
}
