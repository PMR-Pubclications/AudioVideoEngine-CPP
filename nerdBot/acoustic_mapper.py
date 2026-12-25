from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal

AcousticClass = Literal[
    "sonar_echo",
    "human_voice",
    "pass_alarm",
    "distress_knock",
    "fire_crackle",
    "bt_noise_floor",
]


@dataclass(frozen=True)
class AudioFeatureFrame:
    """Spectral/temporal summary emitted by AudioVideoEngine-CPP per frame."""
    timestamp: float
    bearing_deg: float
    rms_db: float
    centroid_hz: float
    tonality: float          # 0.0 (noise/hiss) .. 1.0 (tone/chirp/alarm)
    impulsiveness: float     # 0.0 (steady) .. 1.0 (knock/tap/transient)
    snr_db: float
    range_m: float | None = None


@dataclass(frozen=True)
class IsolatedSoundEvent:
    event_id: str
    kind: AcousticClass
    bearing_deg: float
    sector: str              # "left" | "ahead" | "right"
    confidence: float
    range_m: float | None
    timestamp: float


@dataclass
class BluetoothAudioCleaner:
    """Policy/DSP control hints for cleaning Bluetooth comms without clipping alerts."""
    noise_floor_db: float = -48.0
    voice_band_hz: tuple[float, float] = (300.0, 3400.0)
    pass_alarm_band_hz: tuple[float, float] = (2400.0, 4200.0)
    duck_sonar_on_voice: bool = True

    def build_dsp_profile(self, active_events: list[IsolatedSoundEvent]) -> dict[str, Any]:
        has_voice = any(e.kind == "human_voice" for e in active_events)
        has_alarm = any(e.kind == "pass_alarm" for e in active_events)
        return {
            "bt_link_mode": "narrowband_priority" if has_alarm else "wideband_clean",
            "suppress_stationary_hiss": True,
            "noise_gate_db": self.noise_floor_db + (4.0 if has_voice else 0.0),
            "notch_protect_bands_hz": [self.voice_band_hz, self.pass_alarm_band_hz],
            "sonar_chirp_duck_db": -12.0 if (self.duck_sonar_on_voice and has_voice) else 0.0,
        }


@dataclass
class AcousticRoomMapper:
    """Isolates target sounds and builds a lightweight 2D polar/grid map for smoky rooms."""
    ttl_seconds: float = 8.0
    grid_cell_m: float = 0.75
    events: list[IsolatedSoundEvent] = field(default_factory=list)

    @staticmethod
    def _sector_for_bearing(bearing_deg: float) -> str:
        norm = ((bearing_deg + 180.0) % 360.0) - 180.0
        if norm < -25.0:
            return "left"
        if norm > 25.0:
            return "right"
        return "ahead"

    def classify_frame(self, frame: AudioFeatureFrame) -> IsolatedSoundEvent:
        sector = self._sector_for_bearing(frame.bearing_deg)
        if frame.tonality >= 0.75 and 2200.0 <= frame.centroid_hz <= 4500.0:
            kind: AcousticClass = "pass_alarm"
            conf = min(0.99, 0.65 + frame.tonality * 0.3)
        elif frame.impulsiveness >= 0.70 and frame.snr_db >= 9.0:
            kind = "distress_knock"
            conf = min(0.97, 0.55 + frame.impulsiveness * 0.4)
        elif frame.range_m is not None and frame.snr_db >= 10.0 and frame.tonality >= 0.5:
            kind = "sonar_echo"
            conf = min(0.98, 0.5 + frame.snr_db / 30.0)
        elif 280.0 <= frame.centroid_hz <= 3500.0 and frame.snr_db >= 6.0:
            kind = "human_voice"
            conf = 0.75
        elif frame.rms_db > -25.0 and frame.impulsiveness >= 0.45:
            kind = "fire_crackle"
            conf = 0.65
        else:
            kind = "bt_noise_floor"
            conf = 0.85

        eid = f"SND-{int(frame.timestamp * 1000)}-{sector[:1].upper()}"
        return IsolatedSoundEvent(
            event_id=eid,
            kind=kind,
            bearing_deg=frame.bearing_deg,
            sector=sector,
            confidence=round(conf, 2),
            range_m=frame.range_m,
            timestamp=frame.timestamp,
        )

    def ingest_and_map(self, frames: list[AudioFeatureFrame], now_ts: float) -> dict[str, Any]:
        new_events = [self.classify_frame(f) for f in frames]
        self.events.extend(e for e in new_events if e.kind != "bt_noise_floor")
        self.events = [e for e in self.events if (now_ts - e.timestamp) <= self.ttl_seconds]

        cells: dict[tuple[int, int], dict[str, Any]] = {}
        priority_cues: list[str] = []

        for ev in self.events:
            if ev.range_m is not None:
                rad = math.radians(ev.bearing_deg)
                gx = int(round((ev.range_m * math.sin(rad)) / self.grid_cell_m))
                gy = int(round((ev.range_m * math.cos(rad)) / self.grid_cell_m))
                key = (gx, gy)
                cell = cells.setdefault(key, {"x_cell": gx, "y_cell": gy, "kinds": []})
                if ev.kind not in cell["kinds"]:
                    cell["kinds"].append(ev.kind)

            if ev.kind in ("pass_alarm", "distress_knock"):
                dist_txt = f" at {ev.range_m:.1f} meters" if ev.range_m is not None else ""
                priority_cues.append(f"{ev.kind.replace('_', ' ')} {ev.sector}{dist_txt}")

        # Compact ASCII visual map for HUD/console overlays (kept small for narrow panels).
        visual_rows = [
            f"L: {sum(1 for e in self.events if e.sector == 'left' and e.range_m is not None)} hits",
            f"A: {sum(1 for e in self.events if e.sector == 'ahead' and e.range_m is not None)} hits",
            f"R: {sum(1 for e in self.events if e.sector == 'right' and e.range_m is not None)} hits",
        ]

        if priority_cues:
            spoken = "Priority audio: " + "; ".join(priority_cues[:2]) + "."
        elif cells:
            spoken = f"Acoustic map updated: {len(cells)} active cells across room."
        else:
            spoken = "Bluetooth audio cleaned; no isolated targets."

        return {
            "ok": True,
            "active_events": [e.__dict__ for e in self.events],
            "map_cells": list(cells.values()),
            "visual_summary": " | ".join(visual_rows),
            "spoken_summary": spoken,
        }
