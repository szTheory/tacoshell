#define _POSIX_C_SOURCE 200809L
#include "tacoshell.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int read_save(const char *path, uint8_t *data, size_t *size)
{
    FILE *file = fopen(path, "rb");
    if (!file)
        return errno == ENOENT ? 0 : -1;
    *size = fread(data, 1, TACO_SAVE_SIZE + 1, file);
    const int valid = *size == TACO_SAVE_SIZE && !ferror(file);
    const int closed = fclose(file);
    return valid && closed == 0 ? 0 : -1;
}

static int commit_save(const char *path, const uint8_t data[TACO_SAVE_SIZE])
{
    const char suffix[] = ".XXXXXX";
    const size_t length = strlen(path);
    char *temp = malloc(length + sizeof(suffix));
    if (!temp)
        return -1;
    memcpy(temp, path, length);
    memcpy(temp + length, suffix, sizeof(suffix));

    const int fd = mkstemp(temp);
    if (fd < 0) {
        free(temp);
        return -1;
    }
    size_t offset = 0;
    while (offset < TACO_SAVE_SIZE) {
        const ssize_t written = write(fd, data + offset, TACO_SAVE_SIZE - offset);
        if (written < 0 && errno == EINTR)
            continue;
        if (written <= 0)
            break;
        offset += (size_t)written;
    }
    const int flushed = offset == TACO_SAVE_SIZE && fsync(fd) == 0;
    const int closed = close(fd);
    const int committed = flushed && closed == 0 && rename(temp, path) == 0;
    if (!committed)
        unlink(temp);
    free(temp);
    return committed ? 0 : -1;
}

int main(int argc, char **argv)
{
    if (argc != 5 || (strcmp(argv[4], "observe") != 0 && strcmp(argv[4], "press") != 0)) {
        fprintf(stderr, "usage: tacoshell-diagnostic PROFILE APP SAVE {observe|press}\n");
        return 2;
    }

    uint8_t save[TACO_SAVE_SIZE + 1];
    size_t save_size = 0;
    if (read_save(argv[3], save, &save_size) != 0) {
        fprintf(stderr, "could not read a fixture save\n");
        return 1;
    }
    taco_session *session = taco_open(argv[1], argv[2], save_size ? save : NULL, save_size);
    if (!session) {
        fprintf(stderr, "could not open the requested fixture profile, app or save\n");
        return 1;
    }

    const int pressed = strcmp(argv[4], "press") == 0;
    uint32_t pixels[TACO_PIXEL_COUNT];
    int16_t samples[TACO_AUDIO_SAMPLES];
    const unsigned work = taco_step(session, 1, pressed ? TACO_KEY_ACTION : TACO_KEY_IDLE,
                                    pixels, TACO_PIXEL_COUNT, samples, TACO_AUDIO_SAMPLES);
    if (pressed) {
        taco_save(session, save);
        if (commit_save(argv[3], save) != 0) {
            fprintf(stderr, "could not commit the fixture save\n");
            taco_close(session);
            return 1;
        }
    }

    unsigned marker_row = 0;
    while (marker_row + 1 < TACO_HEIGHT &&
           pixels[marker_row * TACO_WIDTH] != 0x00e8ac32u)
        ++marker_row;
    printf("width=%d height=%d work=%u progress=%" PRIu32
           " marker_row=%u audio_frames=%d first_sample=%d\n",
           TACO_WIDTH, TACO_HEIGHT, work, taco_progress(session),
           marker_row, TACO_AUDIO_FRAMES, samples[0]);
    taco_close(session);
    return 0;
}
