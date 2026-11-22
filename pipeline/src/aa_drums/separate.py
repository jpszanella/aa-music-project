from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from aa_drums.audio import DEFAULT_SAMPLE_RATE, ensure_stereo


@dataclass
class SeparatedStems:
    """Separated drum and drumless (accompaniment) stereo stems."""

    drums: np.ndarray  # shape: (2, samples), float32
    drumless: np.ndarray  # shape: (2, samples), float32
    sample_rate: int


def _resolve_device(device: str) -> str:
    import torch

    if device != "auto":
        return device
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def separate_drums(
    audio: np.ndarray,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    model_name: str = "htdemucs",
    device: str = "auto",
) -> SeparatedStems:
    """Isolate drums and build a drumless mix using HTDemucs.

    Requires optional dependencies: `uv sync --extra separation`.
    """
    try:
        import torch
        from demucs.apply import apply_model
        from demucs.pretrained import get_model
    except ImportError as exc:
        raise RuntimeError(
            "HTDemucs separation requires the optional 'separation' dependencies. "
            "Install them with: uv sync --extra separation "
            "(or pass --skip-separation for already-isolated drum tracks)."
        ) from exc

    stereo = ensure_stereo(audio)
    target_device = _resolve_device(device)
    model = get_model(model_name)
    model.to(target_device)
    model.eval()

    model_sr = int(model.samplerate)
    working_audio = stereo
    if sample_rate != model_sr:
        import librosa

        working_audio = librosa.resample(
            stereo, orig_sr=sample_rate, target_sr=model_sr, axis=-1
        ).astype(np.float32)

    mix_tensor = torch.from_numpy(working_audio).unsqueeze(0).to(target_device)

    with torch.no_grad():
        # sources shape: (batch=1, num_sources, channels=2, samples)
        sources = apply_model(model, mix_tensor, split=True, overlap=0.25, progress=False)[0]

    source_names = list(model.sources)
    if "drums" not in source_names:
        raise RuntimeError(f"Model '{model_name}' does not provide a 'drums' stem: {source_names}")

    drums_idx = source_names.index("drums")
    drums_tensor = sources[drums_idx]
    drumless_tensor = sum(
        (sources[i] for i in range(len(source_names)) if i != drums_idx),
        torch.zeros_like(drums_tensor),
    )

    drums_np = drums_tensor.cpu().numpy().astype(np.float32)
    drumless_np = drumless_tensor.cpu().numpy().astype(np.float32)

    if model_sr != sample_rate:
        import librosa

        drums_np = librosa.resample(
            drums_np, orig_sr=model_sr, target_sr=sample_rate, axis=-1
        ).astype(np.float32)
        drumless_np = librosa.resample(
            drumless_np, orig_sr=model_sr, target_sr=sample_rate, axis=-1
        ).astype(np.float32)

    return SeparatedStems(drums=drums_np, drumless=drumless_np, sample_rate=sample_rate)
