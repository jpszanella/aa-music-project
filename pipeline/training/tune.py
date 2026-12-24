"""Choose one detection threshold per piece on validation recordings and save them.

    python training/tune.py MODEL.onnx VALIDATION_FOLDER
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from aa_drums.audio import load_audio
from aa_drums.evaluate import Score, group_times, read_midi_hits
from aa_drums.neural import PIECES, NeuralDrumTranscriber

GRID = np.round(np.arange(0.2, 0.96, 0.05), 2)


def main(model: str, folder: str) -> None:
    settings = Path(model).with_suffix(".json")
    settings.write_text(json.dumps({"thresholds": {p.value: 0.6 for p in PIECES}}))
    transcriber = NeuralDrumTranscriber(Path(model))
    clips = []
    for wav in sorted(Path(folder).glob("*.wav")):
        audio, sr = load_audio(wav, mono=True)
        truth = group_times(read_midi_hits(wav.with_suffix(".mid")), coarse=False)
        clips.append((transcriber.activations(audio, sr), truth))

    best = {p.value: (0.0, 0.6) for p in PIECES}
    for threshold in GRID:
        transcriber.thresholds = [float(threshold)] * len(PIECES)
        total = Score()
        for acts, truth in clips:
            total.add(truth, group_times(transcriber.decode(acts), coarse=False))
        for piece in PIECES:
            f1 = total.f1(piece.value)
            if f1 > best[piece.value][0]:
                best[piece.value] = (f1, float(threshold))
    settings.write_text(
        json.dumps({"thresholds": {k: v[1] for k, v in best.items()}}, indent=2) + "\n"
    )
    print({k: (round(v[0], 3), v[1]) for k, v in best.items()})


if __name__ == "__main__":
    main(*sys.argv[1:])
