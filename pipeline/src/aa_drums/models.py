from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field, model_validator


class DrumPiece(StrEnum):
    """Standard drumset pieces mapped to General MIDI and PAS notation."""

    KICK = "kick"
    SNARE = "snare"
    HIHAT_CLOSED = "hihat_closed"
    HIHAT_OPEN = "hihat_open"
    TOM_HIGH = "tom_high"
    TOM_MID = "tom_mid"
    TOM_FLOOR = "tom_floor"
    CRASH = "crash"
    RIDE = "ride"


@dataclass(frozen=True)
class DrumNotationSpec:
    """Visual and MIDI specification for a drum piece (PAS standard)."""

    piece: DrumPiece
    instrument_id: str
    name: str
    midi_note: int
    display_step: str
    display_octave: int
    notehead: str  # "normal", "x", "circle-x"
    voice: int  # 1 = hands (stem up), 2 = feet (stem down)
    stem: str  # "up" or "down"


DRUM_SPECS: dict[DrumPiece, DrumNotationSpec] = {
    DrumPiece.KICK: DrumNotationSpec(
        piece=DrumPiece.KICK,
        instrument_id="P1-I36",
        name="Bass Drum",
        midi_note=36,
        display_step="F",
        display_octave=4,
        notehead="normal",
        voice=2,
        stem="down",
    ),
    DrumPiece.SNARE: DrumNotationSpec(
        piece=DrumPiece.SNARE,
        instrument_id="P1-I38",
        name="Snare Drum",
        midi_note=38,
        display_step="C",
        display_octave=5,
        notehead="normal",
        voice=1,
        stem="up",
    ),
    DrumPiece.HIHAT_CLOSED: DrumNotationSpec(
        piece=DrumPiece.HIHAT_CLOSED,
        instrument_id="P1-I42",
        name="Closed Hi-Hat",
        midi_note=42,
        display_step="G",
        display_octave=5,
        notehead="x",
        voice=1,
        stem="up",
    ),
    DrumPiece.HIHAT_OPEN: DrumNotationSpec(
        piece=DrumPiece.HIHAT_OPEN,
        instrument_id="P1-I46",
        name="Open Hi-Hat",
        midi_note=46,
        display_step="G",
        display_octave=5,
        notehead="circle-x",
        voice=1,
        stem="up",
    ),
    DrumPiece.TOM_HIGH: DrumNotationSpec(
        piece=DrumPiece.TOM_HIGH,
        instrument_id="P1-I48",
        name="High Tom",
        midi_note=48,
        display_step="E",
        display_octave=5,
        notehead="normal",
        voice=1,
        stem="up",
    ),
    DrumPiece.TOM_MID: DrumNotationSpec(
        piece=DrumPiece.TOM_MID,
        instrument_id="P1-I45",
        name="Mid Tom",
        midi_note=45,
        display_step="D",
        display_octave=5,
        notehead="normal",
        voice=1,
        stem="up",
    ),
    DrumPiece.TOM_FLOOR: DrumNotationSpec(
        piece=DrumPiece.TOM_FLOOR,
        instrument_id="P1-I43",
        name="Floor Tom",
        midi_note=43,
        display_step="A",
        display_octave=4,
        notehead="normal",
        voice=1,
        stem="up",
    ),
    DrumPiece.CRASH: DrumNotationSpec(
        piece=DrumPiece.CRASH,
        instrument_id="P1-I49",
        name="Crash Cymbal",
        midi_note=49,
        display_step="A",
        display_octave=5,
        notehead="x",
        voice=1,
        stem="up",
    ),
    DrumPiece.RIDE: DrumNotationSpec(
        piece=DrumPiece.RIDE,
        instrument_id="P1-I51",
        name="Ride Cymbal",
        midi_note=51,
        display_step="F",
        display_octave=5,
        notehead="x",
        voice=1,
        stem="up",
    ),
}


class DrumHit(BaseModel):
    """Unquantized drum onset detected in audio."""

    time_sec: float = Field(..., ge=0.0)
    piece: DrumPiece
    velocity: float = Field(default=0.8, ge=0.0, le=1.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    flam: bool = False  # preceded by a grace note on the same drum


class MeasureSync(BaseModel):
    """Exact timestamps for a single measure and its beats."""

    number: int = Field(..., ge=1)
    start_sec: float = Field(..., ge=0.0)
    end_sec: float = Field(..., gt=0.0)
    beats: list[float] = Field(..., min_length=1)
    # Time signature of this measure; `SyncMap` fills it in with its own when left out.
    numerator: int | None = Field(default=None, ge=1)
    denominator: int | None = Field(default=None, ge=1)


class SyncMap(BaseModel):
    """Beat and measure synchronization map for drift-free playback."""

    bpm_avg: float = Field(..., gt=0.0)
    beats_per_measure: int = Field(default=4, ge=1)
    beat_unit: int = Field(default=4, ge=1)
    duration_sec: float = Field(..., gt=0.0)
    measures: list[MeasureSync] = Field(default_factory=list)

    @model_validator(mode="after")
    def _fill_meters(self) -> SyncMap:
        self.measures = [
            m
            if m.numerator
            else m.model_copy(
                update={"numerator": self.beats_per_measure, "denominator": self.beat_unit}
            )
            for m in self.measures
        ]
        return self

    @property
    def time_signature(self) -> str:
        return f"{self.beats_per_measure}/{self.beat_unit}"


class QuantizedHit(BaseModel):
    """Drum hit aligned to a discrete rhythmic slot within a measure."""

    measure: int = Field(..., ge=1)
    slot: int = Field(..., ge=0)
    piece: DrumPiece
    velocity: float = Field(default=0.8, ge=0.0, le=1.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    original_time_sec: float = Field(..., ge=0.0)
    flam: bool = False


class QuantizedScore(BaseModel):
    """Complete quantized drum transcription ready for engraving."""

    title: str = "Untitled Drum Sheet"
    subdivisions_per_beat: int = Field(default=4, ge=1)
    sync_map: SyncMap
    hits: list[QuantizedHit] = Field(default_factory=list)

    @property
    def slots_per_measure(self) -> int:
        """Grid slots in a measure of the song's main time signature."""
        sync = self.sync_map
        return sync.beats_per_measure * 4 * self.subdivisions_per_beat // sync.beat_unit

    def slots_in(self, measure: MeasureSync) -> int:
        """Grid slots in `measure`; `subdivisions_per_beat` counts per quarter note."""
        return measure.numerator * 4 * self.subdivisions_per_beat // measure.denominator


class TranscriptionArtifacts(BaseModel):
    """File paths generated by a pipeline run."""

    output_dir: Path
    drums_audio_path: Path | None = None
    drumless_audio_path: Path | None = None
    sync_map_path: Path
    musicxml_path: Path
    midi_path: Path
    pdf_path: Path
    svg_path: Path
    html_path: Path
    tab_path: Path
    report_path: Path
    bpm_avg: float
    measure_count: int
    hit_count: int
    separation_engine: str = "none"
