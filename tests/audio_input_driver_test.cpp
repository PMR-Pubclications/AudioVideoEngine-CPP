#include "../src/audio_input_driver.hpp"
#include <cassert>
#include <cstdlib>
#include <fstream>
#include <sstream>

// Without a capture device the driver must fail cleanly, never crash or hang.
int main() {
    setenv("SENTINEL_SENSOR_LOG", "/tmp/sentinel_sensor_test.jsonl", 1);
    std::remove("/tmp/sentinel_sensor_test.jsonl");
    AnnonOS::Hardware::AudioInputDriver d("nonexistent_device");
    assert(!d.is_available());
    assert(!d.start_recording("/tmp/should_not_exist.wav"));
    assert(!d.last_error().empty());
    assert(d.stop_recording().empty());

    // The failed start must be recorded as a microphone-off event for Annon-Setinel.
    std::ifstream log("/tmp/sentinel_sensor_test.jsonl");
    std::stringstream contents;
    contents << log.rdbuf();
    assert(contents.str().find("\"sensor\":\"microphone\",\"state\":\"off\"") != std::string::npos);
    return 0;
}
