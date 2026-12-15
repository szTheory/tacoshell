/* Test-only core: src/retro.c with one failure selected by TACO_FAULT.
 *
 * tools/retroarch-check builds this to show that the check can fail. It is not
 * part of the CMake build and must never become part of the product core.
 */
#include <stdlib.h>
#include <unistd.h>

#define retro_run real_run
#define retro_get_memory_size real_memory_size
#define retro_unload_game real_unload
#include "retro.c"
#undef retro_run
#undef retro_get_memory_size
#undef retro_unload_game

static retro_video_refresh_t shown_video;

static bool faulted(const char *name)
{
    const char *fault = getenv("TACO_FAULT");
    return fault && strcmp(fault, name) == 0;
}

static void filtered_video(const void *data, unsigned width, unsigned height, size_t pitch)
{
    static const uint32_t blank[TACO_PIXEL_COUNT];
    static uint32_t first[TACO_PIXEL_COUNT];
    static bool kept;
    if (faulted("blank")) {
        data = blank;
    } else if (faulted("stale")) {
        /* A copy, not a NULL duplicate frame: the frontend would still show
           the core's updated buffer. */
        if (!kept)
            memcpy(first, data, sizeof(first));
        kept = true;
        data = first;
    }
    shown_video(data, width, height, pitch);
}

RETRO_API void retro_run(void)
{
    if (host_video != filtered_video) {
        shown_video = host_video;
        host_video = filtered_video;
    }
    real_run();
    /* Hang on the press, so the check is certainly in the middle of a launch.
       A frame count would race it: a launch can be over within 30 frames. */
    if (faulted("hang") && host_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_A))
        for (;;)
            pause();
}

RETRO_API size_t retro_get_memory_size(unsigned id)
{
    return faulted("no-save") ? 0 : real_memory_size(id);
}

RETRO_API void retro_unload_game(void)
{
    if (faulted("hang-close"))
        for (;;)
            pause();
    real_unload();
}
