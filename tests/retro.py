"""Record the libretro callbacks and simulate frontend-managed save RAM."""

import ctypes as c
from pathlib import Path
import sys


class GameInfo(c.Structure):
    _fields_ = [("path", c.c_char_p), ("data", c.c_void_p),
                ("size", c.c_size_t), ("meta", c.c_char_p)]


def main(library):
    core = c.CDLL(library)
    env_type = c.CFUNCTYPE(c.c_bool, c.c_uint, c.c_void_p)
    video_type = c.CFUNCTYPE(None, c.c_void_p, c.c_uint, c.c_uint, c.c_size_t)
    audio_type = c.CFUNCTYPE(c.c_size_t, c.POINTER(c.c_int16), c.c_size_t)
    poll_type = c.CFUNCTYPE(None)
    input_type = c.CFUNCTYPE(c.c_int16, c.c_uint, c.c_uint, c.c_uint, c.c_uint)
    core.retro_load_game.argtypes = [c.POINTER(GameInfo)]
    core.retro_load_game.restype = c.c_bool
    core.retro_get_memory_data.argtypes = [c.c_uint]
    core.retro_get_memory_data.restype = c.c_void_p
    core.retro_get_memory_size.argtypes = [c.c_uint]
    core.retro_get_memory_size.restype = c.c_size_t
    save_ram = 0
    events = []
    pressed = False

    @env_type
    def environment(command, data):
        value = c.cast(data, c.POINTER(c.c_int))[0] if command == 10 else None
        events.append(("environment", command, value))
        return command == 10 and value == 1

    @video_type
    def video(data, width, height, pitch):
        pixels = c.cast(data, c.POINTER(c.c_uint32))
        events.append(("video", width, height, pitch, pixels[0], pixels[width]))

    @audio_type
    def audio(data, frames):
        silent = not any(data[:frames * 2])
        events.append(("audio", frames, data[0], data[1], silent))
        return frames

    @poll_type
    def poll():
        events.append(("poll",))

    @input_type
    def input_state(port, device, index, key):
        events.append(("input", port, device, index, key))
        return pressed

    core.retro_set_environment(environment)
    core.retro_set_video_refresh(video)
    core.retro_set_audio_sample_batch(audio)
    core.retro_set_input_poll(poll)
    core.retro_set_input_state(input_state)
    core.retro_init()

    data = (Path(__file__).parent / "fixtures" / "keypad-counter.taco").read_bytes()
    fixture = c.create_string_buffer(data)
    game = GameInfo(b"keypad-counter.taco", c.addressof(fixture), len(data), None)
    invalid_game = GameInfo(b"invalid.taco", c.addressof(fixture), 1, None)
    assert not core.retro_load_game(c.byref(invalid_game))
    assert core.retro_load_game(c.byref(game))
    assert events == [("environment", 10, 1)]

    pressed = True
    core.retro_run()
    assert events[1:] == [
        ("poll",), ("input", 0, 1, 0, 8), ("video", 176, 208, 704, 0x152333, 0xe8ac32),
        ("audio", 800, 4096, 4096, False)
    ], events
    assert core.retro_get_memory_size(save_ram) == 8
    committed = c.string_at(core.retro_get_memory_data(save_ram), 8)
    assert committed == b"TSF\x01\x01\x00\x00\x00"
    core.retro_unload_game()
    assert core.retro_get_memory_size(save_ram) == 0

    pressed = False
    events.clear()
    assert core.retro_load_game(c.byref(game))
    c.memmove(core.retro_get_memory_data(save_ram), committed, len(committed))
    core.retro_run()
    assert events[-2:] == [
        ("video", 176, 208, 704, 0x152333, 0xe8ac32), ("audio", 800, 0, 0, True)
    ], events
    assert c.string_at(core.retro_get_memory_data(save_ram), 8) == committed
    core.retro_deinit()
    assert core.retro_get_memory_size(save_ram) == 0


if __name__ == "__main__":
    main(sys.argv[1])
