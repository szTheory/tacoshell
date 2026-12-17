#include "tacoshell.h"

#include <stdio.h>
#include <stdlib.h>

#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "line %d: %s\n", __LINE__, #condition); \
        return EXIT_FAILURE; \
    } \
} while (0)

static int silent(const int16_t *samples)
{
    for (size_t i = 0; i < TACO_AUDIO_SAMPLES; ++i)
        if (samples[i])
            return 0;
    return 1;
}

int main(void)
{
    uint32_t pixels[TACO_PIXEL_COUNT + 1] = {0};
    int16_t samples[TACO_AUDIO_SAMPLES + 1] = {0};
    CHECK(taco_open("RH-29", TACO_FIXTURE_APP, NULL, 0) == NULL);
    CHECK(taco_open(TACO_FIXTURE_PROFILE, "wrong", NULL, 0) == NULL);
    CHECK(taco_open(TACO_FIXTURE_PROFILE, TACO_FIXTURE_APP, NULL, 8) == NULL);
    taco_session *session = taco_open(TACO_FIXTURE_PROFILE, TACO_FIXTURE_APP, NULL, 0);
    CHECK(session);

    CHECK(!taco_step(session, 0, TACO_KEY_ACTION, pixels, TACO_PIXEL_COUNT,
                     samples, TACO_AUDIO_SAMPLES));
    CHECK(!taco_step(session, 1, TACO_KEY_ACTION, pixels, TACO_PIXEL_COUNT - 1,
                     samples, TACO_AUDIO_SAMPLES));
    CHECK(!taco_step(session, 1, TACO_KEY_ACTION, pixels, TACO_PIXEL_COUNT,
                     samples, TACO_AUDIO_SAMPLES - 1));
    CHECK(!taco_step(session, 1, (taco_key)99, pixels, TACO_PIXEL_COUNT,
                     samples, TACO_AUDIO_SAMPLES));
    CHECK(taco_progress(session) == 0 && !pixels[0] && !samples[0]);

    CHECK(taco_step(session, 100, TACO_KEY_ACTION, pixels, TACO_PIXEL_COUNT + 1,
                    samples, TACO_AUDIO_SAMPLES + 1) == 1);
    CHECK(taco_progress(session) == 1);
    CHECK(pixels[0] == 0x00152333u);
    CHECK(pixels[TACO_WIDTH] == 0x00e8ac32u);
    CHECK(samples[0] == 4096 && samples[1] == 4096 && samples[80] == -4096);
    CHECK(pixels[TACO_PIXEL_COUNT] == 0 && samples[TACO_AUDIO_SAMPLES] == 0);

    CHECK(taco_step(session, 1, TACO_KEY_ACTION, pixels, TACO_PIXEL_COUNT,
                    samples, TACO_AUDIO_SAMPLES) == 1);
    CHECK(taco_progress(session) == 1 && silent(samples));
    CHECK(taco_step(session, 1, TACO_KEY_IDLE, pixels, TACO_PIXEL_COUNT,
                    samples, TACO_AUDIO_SAMPLES) == 1);
    CHECK(silent(samples));
    CHECK(taco_step(session, 1, TACO_KEY_ACTION, pixels, TACO_PIXEL_COUNT,
                    samples, TACO_AUDIO_SAMPLES) == 1);
    CHECK(taco_progress(session) == 2);

    uint8_t save[TACO_SAVE_SIZE];
    taco_save(session, save);
    taco_close(session);
    session = taco_open(TACO_FIXTURE_PROFILE, TACO_FIXTURE_APP, save, sizeof(save));
    CHECK(session && taco_progress(session) == 2);
    taco_close(session);
    save[3] = 255;
    CHECK(taco_open(TACO_FIXTURE_PROFILE, TACO_FIXTURE_APP, save, sizeof(save)) == NULL);
    return EXIT_SUCCESS;
}
