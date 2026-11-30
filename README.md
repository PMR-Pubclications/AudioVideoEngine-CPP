# AudioVideoEngine-CPP

A standalone C++ audio/video engine extracted from the original `asset/cpp` project and rebuilt as a native, Linux-first module that remains easy to adapt for Android and iOS toolchains.

## Features

- Cross-platform platform detection
- Linux camera backend via V4L2
- LMS adaptive noise suppression engine
- CMake-based build system
- Standalone repo ready for independent development

## Directory layout

- `include/` public headers
- `src/` implementation files
- `CMakeLists.txt` build configuration

## Build on Linux

```bash
git clone https://github.com/PMR-Pubclications/AudioVideoEngine-CPP.git
cd AudioVideoEngine-CPP
cmake -S . -B build
cmake --build build
./build/audio_video_engine
```

## What this repo includes

- `LMSAdaptiveFilter` for adaptive noise cancellation
- `CameraInterface` and platform abstraction
- Linux camera discovery using `/dev/video*`
- A minimal executable to validate the engine at runtime

## Notes

This project is intentionally lightweight and builds as a standalone C++ engine. The Android/iOS-specific code paths are left as optional extensions rather than forcing a mobile toolchain into the host build.

## Microphone capture and Python bindings

`AnnonOS::Hardware::AudioInputDriver` (`src/audio_input_driver.hpp`) records 16 kHz mono PCM from an ALSA device (default `"default"`, or e.g. `"hw:1,0"`) and writes a WAV file on stop. It needs `libasound2-dev`.

Build the Python module used by Annon (`modules/Annon/scripts/utils/mic_bridge.py`):

```bash
pip install pybind11
cmake -S . -B build -DBUILD_PYTHON_BINDINGS=ON -Dpybind11_DIR=$(python -m pybind11 --cmakedir)
cmake --build build
export AUDIO_ENGINE_PATH=$PWD/build
```

```python
import AudioVideoEngineCPP as e
mic = e.AudioInputDriver("default", 16000)
if mic.is_available() and mic.start_recording("out.wav"):
    wav_bytes = mic.stop_recording()
```
