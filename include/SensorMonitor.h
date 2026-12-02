#pragma once

// Records camera/microphone on/off transitions as JSON lines so Annon-Setinel can flag
// every time a sensor goes dark and the incident package can document it.
// Log path: $SENTINEL_SENSOR_LOG, default var/lib/trust/security/sensor_events.jsonl

#include <chrono>
#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <string>

namespace Sentinel {

enum class Sensor { Camera, Microphone };

class SensorMonitor {
public:
    static SensorMonitor& instance() {
        static SensorMonitor monitor;
        return monitor;
    }

    void markOn(Sensor sensor, const std::string& device) { record(sensor, device, true, ""); }
    void markOff(Sensor sensor, const std::string& device, const std::string& reason) {
        record(sensor, device, false, reason);
    }

    static std::string logPath() {
        const char* env = std::getenv("SENTINEL_SENSOR_LOG");
        return env && *env ? env : "var/lib/trust/security/sensor_events.jsonl";
    }

private:
    std::mutex mutex_;
    std::map<std::string, bool> state_;

    static std::string escape(const std::string& in) {
        std::string out;
        for (char c : in) {
            if (c == '"' || c == '\\') out += '\\';
            if (c == '\n') { out += "\\n"; continue; }
            out += c;
        }
        return out;
    }

    static std::string nowUtc() {
        std::time_t t = std::chrono::system_clock::to_time_t(std::chrono::system_clock::now());
        std::tm tm{};
#ifdef _WIN32
        gmtime_s(&tm, &t);
#else
        gmtime_r(&t, &tm);
#endif
        char buf[32];
        std::strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tm);
        return buf;
    }

    void record(Sensor sensor, const std::string& device, bool on, const std::string& reason) {
        std::lock_guard<std::mutex> lock(mutex_);
        const std::string name = sensor == Sensor::Camera ? "camera" : "microphone";
        const std::string key = name + "|" + device;
        auto it = state_.find(key);
        if (it != state_.end() && it->second == on) return;  // only log transitions
        state_[key] = on;

        const std::filesystem::path path(logPath());
        std::error_code ec;
        if (path.has_parent_path()) std::filesystem::create_directories(path.parent_path(), ec);
        std::ofstream out(path, std::ios::app);
        if (!out) return;
        out << "{\"ts\":\"" << nowUtc() << "\",\"sensor\":\"" << name << "\",\"state\":\""
            << (on ? "on" : "off") << "\",\"device\":\"" << escape(device) << "\"";
        if (!on) out << ",\"reason\":\"" << escape(reason.empty() ? "unknown" : reason) << "\"";
        out << "}\n";
    }
};

}  // namespace Sentinel
