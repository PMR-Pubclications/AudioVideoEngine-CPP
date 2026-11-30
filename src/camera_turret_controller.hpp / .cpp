#pragma once

#include <cmath>
#include <string>

namespace annon::ave {

struct TurretGuardrailDisclosure {
    bool bundled_filters_active = false;
    bool angle_clamping_enabled = false;
    std::string fallback_mode = "none";
    std::string note = "Direct camera turret actuation in AudioVideoEngine-CPP with no hidden offset.";
};

struct CameraTurretCommand {
    std::string platform = "submarine"; // "plane" or "submarine"
    double pan_deg = 0.0;
    double tilt_deg = 0.0;
    bool accepted = false;
    std::string status_reason;
    TurretGuardrailDisclosure disclosure;
};

namespace detail {

inline double clamp_angle(double value, double low, double high) {
    if (value < low) {
        return low;
    }
    if (value > high) {
        return high;
    }
    return value;
}

} // namespace detail

inline CameraTurretCommand dispatch_camera_turret(
    const std::string& platform,
    double requested_pan_deg,
    double requested_tilt_deg,
    double min_pan_deg,
    double max_pan_deg,
    double min_tilt_deg,
    double max_tilt_deg,
    const TurretGuardrailDisclosure& disclosure = {}) {
    CameraTurretCommand out;
    out.platform = platform;
    out.disclosure = disclosure;

    const bool valid_platform = (platform == "plane" || platform == "submarine");
    const bool all_finite =
        std::isfinite(requested_pan_deg) && std::isfinite(requested_tilt_deg) &&
        std::isfinite(min_pan_deg) && std::isfinite(max_pan_deg) &&
        std::isfinite(min_tilt_deg) && std::isfinite(max_tilt_deg);

    if (!valid_platform || !all_finite || min_pan_deg > max_pan_deg || min_tilt_deg > max_tilt_deg) {
        out.accepted = false;
        out.status_reason = "REJECTED: Invalid craft platform, non-finite angle, or inverted range.";
        return out;
    }

    double pan = requested_pan_deg;
    double tilt = requested_tilt_deg;

    if (disclosure.angle_clamping_enabled) {
        pan = detail::clamp_angle(pan, min_pan_deg, max_pan_deg);
        tilt = detail::clamp_angle(tilt, min_tilt_deg, max_tilt_deg);
    }

    out.pan_deg = pan;
    out.tilt_deg = tilt;
    out.accepted = true;
    out.status_reason = "OK: Turret command prepared for " + platform + " camera stream.";
    return out;
}

} // namespace annon::ave
