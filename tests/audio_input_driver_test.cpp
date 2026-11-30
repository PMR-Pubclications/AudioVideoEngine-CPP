#include "../src/audio_input_driver.hpp"
#include <cassert>

// Without a capture device the driver must fail cleanly, never crash or hang.
int main() {
    AnnonOS::Hardware::AudioInputDriver d("nonexistent_device");
    assert(!d.is_available());
    assert(!d.start_recording("/tmp/should_not_exist.wav"));
    assert(!d.last_error().empty());
    assert(d.stop_recording().empty());
    return 0;
}
