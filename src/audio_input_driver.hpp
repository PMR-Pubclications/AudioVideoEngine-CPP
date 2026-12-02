/**
 * Microphone input driver for AnnonOS.
 * Captures 16-bit mono PCM from an ALSA capture device on a background thread,
 * writes a WAV file on stop, and returns the WAV bytes for speech-to-text.
 */

#pragma once

#include <atomic>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "../include/SensorMonitor.h"

#if defined(__linux__) && __has_include(<alsa/asoundlib.h>)
#include <alsa/asoundlib.h>
#define ANNON_HAVE_ALSA 1
#endif

namespace AnnonOS {
namespace Hardware {

class AudioInputDriver {
public:
    // mic_device is an ALSA PCM name such as "default" or "hw:1,0".
    explicit AudioInputDriver(const std::string& mic_device = "default",
                              uint32_t sample_rate = 16000)
        : mic_device_(mic_device), sample_rate_(sample_rate) {}

    ~AudioInputDriver() { stop_recording(); }

    bool is_available() const {
#ifdef ANNON_HAVE_ALSA
        snd_pcm_t* h = nullptr;
        if (snd_pcm_open(&h, mic_device_.c_str(), SND_PCM_STREAM_CAPTURE, 0) < 0) return false;
        snd_pcm_close(h);
        return true;
#else
        return false;
#endif
    }

    bool start_recording(const std::string& output_wav_path) {
        if (recording_) return false;
#ifdef ANNON_HAVE_ALSA
        snd_pcm_t* handle = nullptr;
        int err = snd_pcm_open(&handle, mic_device_.c_str(), SND_PCM_STREAM_CAPTURE, 0);
        if (err < 0) {
            last_error_ = std::string("Cannot open microphone '") + mic_device_ + "': " + snd_strerror(err);
            Sentinel::SensorMonitor::instance().markOff(Sentinel::Sensor::Microphone, mic_device_, "device_unavailable");
            return false;
        }
        err = snd_pcm_set_params(handle, SND_PCM_FORMAT_S16_LE, SND_PCM_ACCESS_RW_INTERLEAVED,
                                 1, sample_rate_, 1, 100000);
        if (err < 0) {
            last_error_ = std::string("Cannot configure microphone: ") + snd_strerror(err);
            snd_pcm_close(handle);
            return false;
        }
        output_path_ = output_wav_path;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            pcm_.clear();
        }
        recording_ = true;
        Sentinel::SensorMonitor::instance().markOn(Sentinel::Sensor::Microphone, mic_device_);
        worker_ = std::thread([this, handle]() { capture_loop(handle); });
        return true;
#else
        (void)output_wav_path;
        last_error_ = "Built without ALSA support";
        Sentinel::SensorMonitor::instance().markOff(Sentinel::Sensor::Microphone, mic_device_, "no_audio_backend");
        return false;
#endif
    }

    // Stops capture, writes the WAV file (if a path was given) and returns the WAV bytes.
    std::vector<uint8_t> stop_recording() {
        if (!recording_.exchange(false)) return {};
        Sentinel::SensorMonitor::instance().markOff(Sentinel::Sensor::Microphone, mic_device_, "recording_stopped");
        if (worker_.joinable()) worker_.join();

        std::vector<uint8_t> wav;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            wav = build_wav(pcm_);
        }
        if (!output_path_.empty()) {
            std::ofstream out(output_path_, std::ios::binary);
            out.write(reinterpret_cast<const char*>(wav.data()), static_cast<std::streamsize>(wav.size()));
        }
        return wav;
    }

    bool is_recording() const { return recording_; }
    const std::string& last_error() const { return last_error_; }
    uint32_t sample_rate() const { return sample_rate_; }

private:
#ifdef ANNON_HAVE_ALSA
    void capture_loop(snd_pcm_t* handle) {
        std::vector<int16_t> buf(1024);
        while (recording_) {
            snd_pcm_sframes_t n = snd_pcm_readi(handle, buf.data(), buf.size());
            if (n < 0) n = snd_pcm_recover(handle, static_cast<int>(n), 1);
            if (n < 0) {
                last_error_ = std::string("Microphone read failed: ") + snd_strerror(static_cast<int>(n));
                break;
            }
            std::lock_guard<std::mutex> lock(mutex_);
            pcm_.insert(pcm_.end(), buf.begin(), buf.begin() + n);
        }
        snd_pcm_close(handle);
    }
#endif

    std::vector<uint8_t> build_wav(const std::vector<int16_t>& pcm) const {
        const uint32_t data_bytes = static_cast<uint32_t>(pcm.size() * sizeof(int16_t));
        const uint32_t byte_rate = sample_rate_ * 2;
        std::vector<uint8_t> out(44 + data_bytes);
        auto put32 = [&](size_t o, uint32_t v) { std::memcpy(&out[o], &v, 4); };
        auto put16 = [&](size_t o, uint16_t v) { std::memcpy(&out[o], &v, 2); };
        std::memcpy(&out[0], "RIFF", 4);
        put32(4, 36 + data_bytes);
        std::memcpy(&out[8], "WAVEfmt ", 8);
        put32(16, 16);
        put16(20, 1);  // PCM
        put16(22, 1);  // mono
        put32(24, sample_rate_);
        put32(28, byte_rate);
        put16(32, 2);
        put16(34, 16);
        std::memcpy(&out[36], "data", 4);
        put32(40, data_bytes);
        if (data_bytes) std::memcpy(&out[44], pcm.data(), data_bytes);
        return out;
    }

    std::string mic_device_;
    uint32_t sample_rate_;
    std::string output_path_;
    std::string last_error_;
    std::atomic<bool> recording_{false};
    std::thread worker_;
    std::mutex mutex_;
    std::vector<int16_t> pcm_;
};

} // namespace Hardware
} // namespace AnnonOS
