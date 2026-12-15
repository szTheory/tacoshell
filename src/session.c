#include "tacoshell.h"

#include <stdlib.h>
#include <string.h>

struct taco_session {
    uint32_t progress;
    taco_key previous_key;
};

static const uint8_t save_tag[] = {'T', 'S', 'F', 1};

taco_session *taco_open(const char *profile, const char *app,
                        const uint8_t *save, size_t save_size)
{
    if (!profile || !app || strcmp(profile, TACO_FIXTURE_PROFILE) != 0 ||
        strcmp(app, TACO_FIXTURE_APP) != 0)
        return NULL;

    uint32_t progress = 0;
    if (save || save_size != 0) {
        if (!save || save_size != TACO_SAVE_SIZE ||
            memcmp(save, save_tag, sizeof(save_tag)) != 0)
            return NULL;

        for (unsigned i = 0; i < 4; ++i)
            progress |= (uint32_t)save[sizeof(save_tag) + i] << (8 * i);
    }

    taco_session *session = malloc(sizeof(*session));
    if (session)
        *session = (taco_session){.progress = progress};
    return session;
}

unsigned taco_step(taco_session *session, unsigned budget, taco_key key,
                   uint32_t *pixels, size_t pixel_count,
                   int16_t *samples, size_t sample_count)
{
    if (!session || !budget || (key != TACO_KEY_IDLE && key != TACO_KEY_ACTION) ||
        !pixels || pixel_count < TACO_PIXEL_COUNT ||
        !samples || sample_count < TACO_AUDIO_SAMPLES)
        return 0;

    const int pressed = key == TACO_KEY_ACTION && session->previous_key == TACO_KEY_IDLE;
    session->previous_key = key;
    if (pressed && session->progress < UINT32_MAX)
        ++session->progress;

    const unsigned marker = session->progress % TACO_HEIGHT;
    for (unsigned y = 0; y < TACO_HEIGHT; ++y) {
        for (unsigned x = 0; x < TACO_WIDTH; ++x)
            pixels[y * TACO_WIDTH + x] = y == marker ? 0x00e8ac32u : 0x00152333u;
    }

    for (unsigned frame = 0; frame < TACO_AUDIO_FRAMES; ++frame) {
        const int16_t sample = !pressed ? 0 : (frame % 80 < 40 ? 4096 : -4096);
        samples[frame * 2] = sample;
        samples[frame * 2 + 1] = sample;
    }
    return 1;
}

uint32_t taco_progress(const taco_session *session)
{
    return session->progress;
}

void taco_save(const taco_session *session, uint8_t save[TACO_SAVE_SIZE])
{
    memcpy(save, save_tag, sizeof(save_tag));
    for (unsigned i = 0; i < 4; ++i)
        save[sizeof(save_tag) + i] = (uint8_t)(session->progress >> (8 * i));
}

void taco_close(taco_session *session)
{
    free(session);
}
