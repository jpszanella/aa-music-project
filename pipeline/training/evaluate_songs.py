"""Measure whole songs, from audio to sheet, on MDB Drums (23 annotated recordings).

    python training/evaluate_songs.py MDB_DRUMS_FOLDER RESULTS.json [--routes mix-hpss ...]

The folder is `MDB Drums` of https://github.com/CarlSouthall/MDBDrums. Its licence is
CC BY-NC-SA 4.0: measure with it, but do not train on it or ship anything made from it.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from aa_drums import pipeline
from aa_drums.audio import load_audio
from aa_drums.evaluate import FAMILY, TOLERANCE_SEC, Score, match_count
from aa_drums.models import DrumPiece
from aa_drums.neural import NeuralDrumTranscriber
from aa_drums.pipeline import PipelineConfig, run_pipeline
from aa_drums.separate import SeparatedStems, separate_drums
from aa_drums.transcribe import SpectralDrumTranscriber

# Subclasses to the families of the sheet. Tambourine and similar are not drum kit notes.
FAMILIES = {
    "kick": {"KD"},
    "snare": {"SD", "SDB", "SDD", "SDF", "SDG", "SDNS", "SST"},
    "hihat": {"CHH", "OHH"},
    "tom": {"HIT", "MHT", "HFT", "LFT"},
    "cymbal": {"RDC", "RDB", "CRC", "CHC", "SPC"},
}
UNWRITTEN = {"hihat": {"PHH"}}  # real strokes the sheet does not write: neither right nor wrong
BEAT_TOLERANCE = 0.07

# name: (audio, pipeline options). `studio` is the drum track of the session: a perfect separator.
ROUTES = {
    "mix-hpss": ("mix", {"separation_backend": "hpss"}),
    "mix-hpss-neural": ("mix", {"separation_backend": "hpss", "engine": "neural"}),
    "mix-htdemucs": ("mix", {"separation_backend": "htdemucs"}),
    "mix-htdemucs-spectral": ("mix", {"separation_backend": "htdemucs", "engine": "spectral"}),
    "studio": ("drum", {"skip_separation": True}),
    "studio-spectral": ("drum", {"skip_separation": True, "engine": "spectral"}),
}


def merge(times: list[float]) -> list[float]:
    kept: list[float] = []
    for t in sorted(times):
        if not kept or t - kept[-1] > TOLERANCE_SEC:
            kept.append(t)
    return kept


def read_columns(path: Path) -> list[list[str]]:
    return [line.split() for line in path.read_text().splitlines() if line.strip()]


def drop_unwritten(truth: list[float], found: list[float], unwritten: list[float]) -> list[float]:
    """Remove detections explained only by a stroke that is not written."""

    def near(times: list[float], t: float) -> bool:
        return any(abs(t - other) <= TOLERANCE_SEC for other in times)

    return [t for t in found if near(truth, t) or not near(unwritten, t)]


def counts(notes: list[tuple[float, str]], found: dict[str, list[float]]) -> dict[str, list[int]]:
    """[right, extra, missing] per family."""
    result = {}
    for family, labels in FAMILIES.items():
        truth = merge([t for t, label in notes if label in labels])
        unwritten = [t for t, label in notes if label in UNWRITTEN.get(family, ())]
        hits = drop_unwritten(truth, merge(found.get(family, [])), unwritten)
        right = match_count(truth, hits)
        result[family] = [right, len(hits) - right, len(truth) - right]
    return result


def by_family(pairs: list[tuple[DrumPiece, float]]) -> dict[str, list[float]]:
    grouped: dict[str, list[float]] = {}
    for piece, time in pairs:
        grouped.setdefault(FAMILY[piece], []).append(time)
    return grouped


def beat_f1(truth: list[float], found: list[float]) -> float:
    right = match_count(truth, found, BEAT_TOLERANCE)
    return 2 * right / max(1, len(truth) + len(found))


def use_ready_stem(path: Path) -> None:
    """Make the pipeline read a drum stem separated earlier, for example on a GPU."""

    def separate(audio: np.ndarray, sample_rate: int, **_: object) -> SeparatedStems:
        drums, _ = load_audio(path, sample_rate=sample_rate, mono=False)
        length = min(audio.shape[-1], drums.shape[-1])
        drums = drums[..., :length]
        return SeparatedStems(drums, audio[..., :length] - drums, sample_rate, "htdemucs")

    pipeline.separate_drums = separate


def measure(job: tuple[str, str, str, Path | None]) -> dict:
    root, song, route, stems = Path(job[0]), job[1], job[2], job[3]
    if stems and "htdemucs" in route:
        use_ready_stem(stems / f"{song}_Sep.wav")
    else:
        pipeline.separate_drums = separate_drums
    kind, options = ROUTES[route]
    name = f"{song}_MIX.wav" if kind == "mix" else f"{song}_Drum.wav"
    audio = root / "audio" / ("full_mix" if kind == "mix" else "drum_only") / name
    notes = [
        (float(time), label)
        for time, label in read_columns(root / "annotations/subclass" / f"{song}_subclass.txt")
    ]
    beats = [
        (float(row[0]), int(row[1]))
        for row in read_columns(root / "annotations/beats" / f"{song}_MIX.beats")
    ]

    with tempfile.TemporaryDirectory() as folder:
        artifacts = run_pipeline(audio, folder, PipelineConfig(**options))
        out = Path(artifacts.output_dir)
        report = json.loads((out / "report.json").read_text())
        bars = json.loads((out / "sync_map.json").read_text())["measures"]
        rhythm = json.loads((out / "rhythm.json").read_text())
        stem = out / "drums.wav" if kind == "mix" else audio
        neural = report["transcription_engine"] == "NeuralDrumTranscriber"
        # When forced on a mix without HTDemucs the pipeline gives the model the whole mix.
        source = audio if route == "mix-hpss-neural" else stem
        samples, rate = load_audio(source, mono=neural)
        engine = NeuralDrumTranscriber() if neural else SpectralDrumTranscriber()
        raw = engine.transcribe(np.asarray(samples), rate)

    sheet, grid = [], []
    for bar, shape in zip(bars, rhythm, strict=True):
        length = bar["end_sec"] - bar["start_sec"]
        grid += [bar["start_sec"] + length * i / bar["numerator"] for i in range(bar["numerator"])]
        for piece, slots in shape["hits"].items():
            sheet += [
                (DrumPiece(piece), bar["start_sec"] + length * s / shape["slots"]) for s in slots
            ]
    # Bars outside the annotated stretch cannot be judged.
    first, last = beats[0][0] - BEAT_TOLERANCE, beats[-1][0] + BEAT_TOLERANCE
    grid = [t for t in grid if first <= t <= last]
    starts = [bar["start_sec"] for bar in bars if first <= bar["start_sec"] <= last]
    true_starts = [t for t, number in beats if number == 1]
    return {
        "song": song.removeprefix("MusicDelta_"),
        "route": route,
        "heard": counts(notes, by_family([(h.piece, h.time_sec) for h in raw])),
        "sheet": counts(notes, by_family(sheet)),
        "bars": len(true_starts),
        "beat_f1": round(beat_f1([t for t, _ in beats], grid), 3),
        "bar_start_f1": round(beat_f1(true_starts, starts), 3),
        "bpm": report["bpm_avg"],
        "true_bpm": round(60 / float(np.median(np.diff([t for t, _ in beats]))), 1),
    }


def total(rows: list[dict], key: str) -> Score:
    score = Score()
    for row in rows:
        for family, (right, extra, missing) in row[key].items():
            score.tp[family] += right
            score.fp[family] += extra
            score.fn[family] += missing
    return score


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--routes", nargs="+", default=["mix-hpss", "studio"], choices=ROUTES)
    parser.add_argument("--stems", type=Path, help="folder with NAME_Sep.wav drum stems")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    mixes = sorted(
        (args.folder / "audio/full_mix").glob("*_MIX.wav"), key=lambda p: -p.stat().st_size
    )
    jobs = [
        (str(args.folder), wav.name.removesuffix("_MIX.wav"), route, args.stems)
        for wav in mixes
        for route in args.routes
    ]
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(measure, jobs))
    args.results.write_text(json.dumps(rows, indent=1))

    for route in args.routes:
        mine = [row for row in rows if row["route"] == route]
        sheet = total(mine, "sheet")
        wrong = sum(sheet.fp.values()) + sum(sheet.fn.values())
        print(f"\n{route}: heard {total(mine, 'heard').as_dict()}\n  sheet {sheet.as_dict()}")
        print(
            f"  corrections per bar {wrong / sum(r['bars'] for r in mine):.1f}"
            f"  beats {np.median([r['beat_f1'] for r in mine]):.2f}"
            f"  bar starts {np.median([r['bar_start_f1'] for r in mine]):.2f} (medians)"
        )


if __name__ == "__main__":
    main()
