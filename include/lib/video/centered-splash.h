/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef VALIDLOADER_CENTERED_SPLASH_H
#define VALIDLOADER_CENTERED_SPLASH_H

#include <stdint.h>
#include <lib/video/font.h>

#define VALIDLOADER_SPLASH_TEXT "validloader"
#define VALIDLOADER_SPLASH_LENGTH 11
struct validloader_splash_box { int x, y, width, height, scale; };
typedef void (*validloader_splash_pixel)(void *, int, int, uint32_t);

/* Shared by the real bare loader, service UI and native/ARM64 fixtures. */
static inline int validloader_splash_layout(int width, int height,
                                           struct validloader_splash_box *box)
{
    int scale = 3;
    if (!box || width < VALIDLOADER_SPLASH_LENGTH * FONTW || height < FONTH ||
        width > 8192 || height > 8192)
        return -1;
    while (scale > 1 && (VALIDLOADER_SPLASH_LENGTH * FONTW * scale > width - 32 ||
                         FONTH * scale > height - 32))
        scale--;
    box->scale = scale;
    box->width = VALIDLOADER_SPLASH_LENGTH * FONTW * scale;
    box->height = FONTH * scale;
    box->x = (width - box->width) / 2;
    box->y = (height - box->height) / 2;
    return 0;
}

static inline int validloader_splash_render(void *surface,
        validloader_splash_pixel pixel, int width, int height)
{
    struct validloader_splash_box box;
    const char *name = VALIDLOADER_SPLASH_TEXT;
    if (!pixel || validloader_splash_layout(width, height, &box))
        return -1;
    for (int y = 0; y < height; y++)
        for (int x = 0; x < width; x++)
            pixel(surface, x, y, 0xff000000U);
    for (int n = 0; n < VALIDLOADER_SPLASH_LENGTH; n++)
        for (int y = 0; y < FONTH; y++)
            for (int x = 0; x < FONTW; x++)
                if (letters[font_index(name[n])][y] & (0x80U >> x))
                    for (int dy = 0; dy < box.scale; dy++)
                        for (int dx = 0; dx < box.scale; dx++)
                            pixel(surface, box.x + (n * FONTW + x) * box.scale + dx,
                                  box.y + y * box.scale + dy, 0xffffffffU);
    return 0;
}
#endif
