"""Cache features and frame labels for a folder of `name.wav` + `name.mid` pairs.

    python training/prepare.py FOLDER CACHE.npz
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import mido
import numpy as np
import soundfile as sf

from aa_drums.audio import load_audio
from aa_drums.evaluate import read_midi_hits
from aa_drums.features import FRAMES_PER_SEC, mel_power
from aa_drums.models import DrumPiece

PIECES = list(DrumPiece)  # output order of the model; beat and downbeat follow


def beat_times(path: Path, duration: float) -> tuple[np.ndarray, np.ndarray] | None:
    """Metronome grid of a 4/4 recording (these datasets were played to a click)."""
    midi = mido.MidiFile(path)
    tempo, meter = None, (4, 4)
    for track in midi.tracks:
        for msg in track:
            if msg.type == "set_tempo" and tempo is None:
                tempo = msg.tempo / 1e6
            elif msg.type == "time_signature":
                meter = (msg.numerator, msg.denominator)
    if tempo is None or meter != (4, 4):
        return None
    beats = np.arange(0.0, duration, tempo)
    return beats, beats[::4]


def mark(target: np.ndarray, column: int, time_sec: float) -> None:
    frame = int(round(time_sec * FRAMES_PER_SEC))
    for offset, value in ((-1, 0.5), (0, 1.0), (1, 0.5)):
        if 0 <= frame + offset < len(target):
            target[frame + offset, column] = max(target[frame + offset, column], value)


def one(wav: Path):
    mid = wav.with_suffix(".mid")
    try:
        sf.info(str(wav))
        audio, _ = load_audio(wav, mono=True)
        mel = mel_power(audio)
        target = np.zeros((len(mel), len(PIECES) + 2), dtype=np.float32)
        for hit in read_midi_hits(mid):
            mark(target, PIECES.index(hit.piece), hit.time_sec)
        grid = beat_times(mid, len(audio) / 44_100)
        if grid:
            for column, times in enumerate(grid, start=len(PIECES)):
                for t in times:
                    mark(target, column, t)
        return mel.astype(np.float16), (target * 2).astype(np.uint8), bool(grid)
    except Exception as exc:  # a truncated file must not stop the run
        print(f"skip {wav.name}: {exc}", file=sys.stderr)
        return None


def main(folder: str, out: str) -> None:
    wavs = [w for w in sorted(Path(folder).glob("*.wav")) if w.with_suffix(".mid").is_file()]
    with ProcessPoolExecutor(4) as pool:
        items = [i for i in pool.map(one, wavs, chunksize=4) if i]
    np.savez(
        out,
        mel=np.concatenate([i[0] for i in items]),
        target=np.concatenate([i[1] for i in items]),
        length=np.array([len(i[0]) for i in items]),
        has_grid=np.array([i[2] for i in items]),
    )
    print(out, len(items), "clips", sum(len(i[0]) for i in items) / FRAMES_PER_SEC / 3600, "h")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
