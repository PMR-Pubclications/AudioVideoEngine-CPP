from __future__ import annotations

import math
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from acoustic_mapper import AcousticRoomMapper, AudioFeatureFrame, IsolatedSoundEvent

SoundRole = Literal["suppress_noise", "priority_alert", "map_target", "voice_keep"]


@dataclass(frozen=True)
class LearnedSignature:
    label: str
    role: SoundRole
    centroid_hz: float
    tonality: float
    impulsiveness: float
    rms_db: float
    sample_count: int
    updated_at: int


class AcousticTrainer:
    """Stores and matches firefighter-labeled sound signatures locally."""

    def __init__(self, db_path: Path, max_distance: float = 0.35) -> None:
        self.db_path = db_path
        self.max_distance = max_distance
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sound_signatures (
                    label TEXT PRIMARY KEY,
                    role TEXT NOT NULL CHECK (role IN ('suppress_noise', 'priority_alert', 'map_target', 'voice_keep')),
                    centroid_hz REAL NOT NULL,
                    tonality REAL NOT NULL,
                    impulsiveness REAL NOT NULL,
                    rms_db REAL NOT NULL,
                    sample_count INTEGER NOT NULL DEFAULT 1,
                    updated_at INTEGER NOT NULL
                )
                """
            )

    def learn_sample(self, label: str, role: SoundRole, frame: AudioFeatureFrame) -> LearnedSignature:
        key = label.strip().lower().replace(" ", "_")
        now = int(time.time())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sound_signatures WHERE label = ?",
                (key,),
            ).fetchone()

            if row is None:
                sig = LearnedSignature(
                    label=key,
                    role=role,
                    centroid_hz=frame.centroid_hz,
                    tonality=frame.tonality,
                    impulsiveness=frame.impulsiveness,
                    rms_db=frame.rms_db,
                    sample_count=1,
                    updated_at=now,
                )
            else:
                n = int(row["sample_count"])
                n1 = n + 1
                sig = LearnedSignature(
                    label=key,
                    role=role,
                    centroid_hz=(row["centroid_hz"] * n + frame.centroid_hz) / n1,
                    tonality=(row["tonality"] * n + frame.tonality) / n1,
                    impulsiveness=(row["impulsiveness"] * n + frame.impulsiveness) / n1,
                    rms_db=(row["rms_db"] * n + frame.rms_db) / n1,
                    sample_count=n1,
                    updated_at=now,
                )

            conn.execute(
                """
                INSERT INTO sound_signatures
                    (label, role, centroid_hz, tonality, impulsiveness, rms_db, sample_count, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(label) DO UPDATE SET
                    role = excluded.role,
                    centroid_hz = excluded.centroid_hz,
                    tonality = excluded.tonality,
                    impulsiveness = excluded.impulsiveness,
                    rms_db = excluded.rms_db,
                    sample_count = excluded.sample_count,
                    updated_at = excluded.updated_at
                """,
                (
                    sig.label,
                    sig.role,
                    sig.centroid_hz,
                    sig.tonality,
                    sig.impulsiveness,
                    sig.rms_db,
                    sig.sample_count,
                    sig.updated_at,
                ),
            )
            return sig

    def match(self, frame: AudioFeatureFrame) -> tuple[LearnedSignature, float] | None:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM sound_signatures").fetchall()

        best: tuple[LearnedSignature, float] | None = None
        for row in rows:
            # Normalize each axis so Hz scale doesn't drown out tonality/impulsiveness.
            d_freq = (frame.centroid_hz - row["centroid_hz"]) / 1500.0
            d_tone = frame.tonality - row["tonality"]
            d_imp = frame.impulsiveness - row["impulsiveness"]
            d_rms = (frame.rms_db - row["rms_db"]) / 20.0
            dist = math.sqrt(d_freq**2 + d_tone**2 + d_imp**2 + d_rms**2)

            if dist <= self.max_distance and (best is None or dist < best[1]):
                sig = LearnedSignature(
                    label=row["label"],
                    role=row["role"],
                    centroid_hz=row["centroid_hz"],
                    tonality=row["tonality"],
                    impulsiveness=row["impulsiveness"],
                    rms_db=row["rms_db"],
                    sample_count=row["sample_count"],
                    updated_at=row["updated_at"],
                )
                best = (sig, dist)
        return best


class TrainedAcousticMapper(AcousticRoomMapper):
    """Uses firefighter-trained signatures first, then falls back to baseline classification."""

    def __init__(self, trainer: AcousticTrainer, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.trainer = trainer
        self.last_frame: AudioFeatureFrame | None = None

    def classify_frame(self, frame: AudioFeatureFrame) -> IsolatedSoundEvent:
        self.last_frame = frame
        sector = self._sector_for_bearing(frame.bearing_deg)
        matched = self.trainer.match(frame)

        if matched is not None:
            sig, dist = matched
            conf = round(max(0.55, min(0.99, 1.0 - dist)), 2)
            if sig.role == "suppress_noise":
                kind = "bt_noise_floor"
            elif sig.role == "priority_alert":
                kind = "pass_alarm"
            elif sig.role == "voice_keep":
                kind = "human_voice"
            else:
                kind = "distress_knock" if sig.impulsiveness >= 0.5 else "sonar_echo"

            return IsolatedSoundEvent(
                event_id=f"TRN-{int(frame.timestamp * 1000)}-{sig.label[:6]}",
                kind=kind,  # type: ignore[arg-type]
                bearing_deg=frame.bearing_deg,
                sector=sector,
                confidence=conf,
                range_m=frame.range_m,
                timestamp=frame.timestamp,
            )

        return super().classify_frame(frame)

    def tag_last_frame(self, label: str, role: SoundRole) -> dict[str, Any]:
        if self.last_frame is None:
            return {"ok": False, "error": "no_audio_frame_captured", "spoken_summary": "No audio sample captured to train."}
        sig = self.trainer.learn_sample(label=label, role=role, frame=self.last_frame)
        spoken = f"Learned {sig.label} as {sig.role.replace('_', ' ')}, sample {sig.sample_count}."
        return {"ok": True, "signature": sig.__dict__, "spoken_summary": spoken}
