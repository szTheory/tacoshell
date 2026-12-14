#include "tacoshell.h"

#include <libretro.h>
#include <string.h>

static retro_environment_t host_environment;
static retro_video_refresh_t host_video;
static retro_audio_sample_batch_t host_audio;
static retro_input_poll_t host_poll;
static retro_input_state_t host_input;
static taco_session *session;
static uint8_t save[TACO_SAVE_SIZE];
static bool restore_pending;

void retro_set_environment(retro_environment_t callback) { host_environment = callback; }
void retro_set_video_refresh(retro_video_refresh_t callback) { host_video = callback; }
void retro_set_audio_sample(retro_audio_sample_t callback) { (void)callback; }
void retro_set_audio_sample_batch(retro_audio_sample_batch_t callback) { host_audio = callback; }
void retro_set_input_poll(retro_input_poll_t callback) { host_poll = callback; }
void retro_set_input_state(retro_input_state_t callback) { host_input = callback; }

unsigned retro_api_version(void) { return RETRO_API_VERSION; }
void retro_init(void) {}
void retro_deinit(void) { retro_unload_game(); }
unsigned retro_get_region(void) { return RETRO_REGION_NTSC; }

void retro_get_system_info(struct retro_system_info *info)
{
    *info = (struct retro_system_info){
        .library_name = "TacoShell Fixture",
        .library_version = "0.1.0",
        .valid_extensions = "taco",
    };
}

void retro_get_system_av_info(struct retro_system_av_info *info)
{
    *info = (struct retro_system_av_info){
        .geometry = {TACO_WIDTH, TACO_HEIGHT, TACO_WIDTH, TACO_HEIGHT,
                     (float)TACO_WIDTH / TACO_HEIGHT},
        .timing = {TACO_FRAME_HZ, TACO_AUDIO_HZ},
    };
}

bool retro_load_game(const struct retro_game_info *game)
{
    static const char fixture[] = "TacoShell keypad-counter 1\n";
    enum retro_pixel_format pixel_format = RETRO_PIXEL_FORMAT_XRGB8888;
    if (session || !game || !game->data || game->size != sizeof(fixture) - 1 ||
        memcmp(game->data, fixture, game->size) != 0 ||
        !host_environment || !host_environment(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, &pixel_format))
        return false;
    session = taco_open(TACO_FIXTURE_PROFILE, TACO_FIXTURE_APP, NULL, 0);
    if (!session)
        return false;
    taco_save(session, save);
    restore_pending = true;
    return true;
}

void retro_unload_game(void)
{
    taco_close(session);
    session = NULL;
    restore_pending = false;
}

void retro_reset(void) { restore_pending = session != NULL; }

void retro_run(void)
{
    static uint32_t frame[TACO_PIXEL_COUNT];
    static int16_t pcm[TACO_AUDIO_SAMPLES];
    if (!session)
        return;

    /* A frontend can populate save RAM after retro_load_game returns. */
    if (restore_pending) {
        taco_session *restored = taco_open(TACO_FIXTURE_PROFILE, TACO_FIXTURE_APP,
                                           save, sizeof(save));
        if (!restored)
            return;
        taco_close(session);
        session = restored;
        restore_pending = false;
    }

    host_poll();
    const bool action = host_input(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_A) != 0;
    taco_step(session, 1, action ? TACO_KEY_ACTION : TACO_KEY_IDLE,
              frame, TACO_PIXEL_COUNT, pcm, TACO_AUDIO_SAMPLES);
    taco_save(session, save);
    host_video(frame, TACO_WIDTH, TACO_HEIGHT, TACO_WIDTH * sizeof(*frame));
    host_audio(pcm, TACO_AUDIO_FRAMES);
}

void *retro_get_memory_data(unsigned id)
{
    return session && id == RETRO_MEMORY_SAVE_RAM ? save : NULL;
}

size_t retro_get_memory_size(unsigned id)
{
    return retro_get_memory_data(id) ? sizeof(save) : 0;
}

void retro_set_controller_port_device(unsigned port, unsigned device)
{
    (void)port;
    (void)device;
}

bool retro_load_game_special(unsigned type, const struct retro_game_info *game, size_t count)
{
    (void)type;
    (void)game;
    (void)count;
    return false;
}

size_t retro_serialize_size(void) { return 0; }
bool retro_serialize(void *data, size_t size) { (void)data; (void)size; return false; }
bool retro_unserialize(const void *data, size_t size) { (void)data; (void)size; return false; }
void retro_cheat_reset(void) {}
void retro_cheat_set(unsigned index, bool enabled, const char *code)
{
    (void)index;
    (void)enabled;
    (void)code;
}
