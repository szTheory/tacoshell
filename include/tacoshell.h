#ifndef TACOSHELL_H
#define TACOSHELL_H

#include <stddef.h>
#include <stdint.h>

enum {
    TACO_WIDTH = 176,
    TACO_HEIGHT = 208,
    TACO_PIXEL_COUNT = TACO_WIDTH * TACO_HEIGHT,
    TACO_FRAME_HZ = 60,
    TACO_AUDIO_HZ = 48000,
    TACO_AUDIO_FRAMES = TACO_AUDIO_HZ / TACO_FRAME_HZ,
    TACO_AUDIO_SAMPLES = TACO_AUDIO_FRAMES * 2,
    TACO_SAVE_SIZE = 8
};

#define TACO_FIXTURE_PROFILE "tacoshell-fixture"
#define TACO_FIXTURE_APP "keypad-counter"

typedef struct taco_session taco_session;

typedef enum {
    TACO_KEY_IDLE,
    TACO_KEY_ACTION
} taco_key;

/* Pass NULL and zero for a new session. The caller owns the returned session. */
taco_session *taco_open(const char *profile, const char *app,
                        const uint8_t *save, size_t save_size);

/* One frame consumes one work unit. Zero budget or invalid arguments leave
 * session and output unchanged. Pixels are XRGB8888. Audio is interleaved stereo. */
unsigned taco_step(taco_session *session, unsigned budget, taco_key key,
                   uint32_t *pixels, size_t pixel_count,
                   int16_t *samples, size_t sample_count);

uint32_t taco_progress(const taco_session *session);
void taco_save(const taco_session *session, uint8_t save[TACO_SAVE_SIZE]);
void taco_close(taco_session *session);

#endif
