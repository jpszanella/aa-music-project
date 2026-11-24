from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from typing import Any, Literal

import librosa
import numpy as np

from aa_drums.audio import DEFAULT_SAMPLE_RATE, ensure_stereo

SeparationBackend = Literal["auto", "htdemucs", "hpss"]

_DEMUCS_MODEL_CACHE: dict[tuple[str, str], Any] = {}


@dataclass
class SeparatedStems:
    """Separated drum and drumless (accompaniment) stereo stems."""

    drums: np.ndarray  # shape: (2, samples), float32
    drumless: np.ndarray  # shape: (2, samples), float32
    sample_rate: int
    engine: str = "htdemucs"


def is_htdemucs_available() -> bool:
    """Return True if PyTorch and Demucs are installed in the current environment."""
    return (
        importlib.util.find_spec("torch") is not None
        and importlib.util.find_spec("demucs") is not None
    )


def _resolve_device(device: str) -> str:
    import torch

    if device != "auto":
        return device
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def separate_drums_hpss(
    audio: np.ndarray,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    percussive_margin: float = 2.0,
) -> SeparatedStems:
    """Fast CPU percussive/harmonic source separation using librosa HPSS soft masking.

    Computes a shared harmonic/percussive time-frequency mask from the mono sum and
    applies it to both stereo channels so full-length songs process in seconds on CPU
    without requiring PyTorch/Demucs.
    """
    stereo = ensure_stereo(audio)
    n_samples = stereo.shape[-1]
    if n_samples < 2048 or float(np.max(np.abs(stereo))) < 1e-6:
        return SeparatedStems(
            drums=stereo.astype(np.float32),
            drumless=np.zeros_like(stereo, dtype=np.float32),
            sample_rate=sample_rate,
            engine="hpss",
        )

    n_fft = 1024
    hop_length = 512
    mono = np.mean(stereo, axis=0, dtype=np.float32)
    mono_mag = np.abs(librosa.stft(mono, n_fft=n_fft, hop_length=hop_length))
    mask_h, mask_p = librosa.decompose.hpss(
        mono_mag,
        kernel_size=17,
        margin=(1.0, percussive_margin),
        mask=True,
    )

    drums_channels: list[np.ndarray] = []
    drumless_channels: list[np.ndarray] = []
    for ch in range(stereo.shape[0]):
        stft_ch = librosa.stft(stereo[ch], n_fft=n_fft, hop_length=hop_length)
        perc = librosa.istft(stft_ch * mask_p, hop_length=hop_length, length=n_samples)
        harm = librosa.istft(stft_ch * mask_h, hop_length=hop_length, length=n_samples)
        drums_channels.append(perc.astype(np.float32))
        drumless_channels.append(harm.astype(np.float32))

    return SeparatedStems(
        drums=np.stack(drums_channels, axis=0),
        drumless=np.stack(drumless_channels, axis=0),
        sample_rate=sample_rate,
        engine="hpss",
    )


def separate_drums(
    audio: np.ndarray,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    model_name: str = "htdemucs",
    device: str = "auto",
    backend: SeparationBackend = "auto",
) -> SeparatedStems:
    """Isolate drums and build a drumless mix.

    - `backend="htdemucs"`: neural separation via HTDemucs (`uv sync --extra separation`).
    - `backend="hpss"`: fast built-in harmonic-percussive separation via librosa.
    - `backend="auto"`: uses HTDemucs when installed, otherwise falls back to HPSS.
    """
    if backend == "hpss" or (backend == "auto" and not is_htdemucs_available()):
        return separate_drums_hpss(audio=audio, sample_rate=sample_rate)

    try:
        import torch
        from demucs.apply import apply_model
        from demucs.pretrained import get_model
    except ImportError as exc:
        raise RuntimeError(
            "HTDemucs separation requires the optional 'separation' dependencies. "
            "Install them with: uv sync --extra separation "
            "(or use --separation hpss / --skip-separation)."
        ) from exc

    stereo = ensure_stereo(audio)
    target_device = _resolve_device(device)
    cache_key = (model_name, target_device)
    model = _DEMUCS_MODEL_CACHE.get(cache_key)
    if model is None:
        model = get_model(model_name)
        model.to(target_device)
        model.eval()
        _DEMUCS_MODEL_CACHE[cache_key] = model

    model_sr = int(model.samplerate)
    working_audio = stereo
    if sample_rate != model_sr:
        working_audio = librosa.resample(
            stereo, orig_sr=sample_rate, target_sr=model_sr, axis=-1
        ).astype(np.float32)

    # Keep full mix in host RAM and let Demucs stream chunks to GPU (`device=target_device`)
    mix_tensor = torch.from_numpy(working_audio).unsqueeze(0)

    with torch.no_grad():
        # sources shape: (batch=1, num_sources, channels=2, samples)
        sources = apply_model(
            model,
            mix_tensor,
            device=target_device,
            split=True,
            overlap=0.25,
            progress=False,
        )[0]

    source_names = list(model.sources)
    if "drums" not in source_names:
        raise RuntimeError(f"Model '{model_name}' does not provide a 'drums' stem: {source_names}")

    drums_idx = source_names.index("drums")
    drums_tensor = sources[drums_idx].cpu()
    drumless_tensor = sum(
        (sources[i].cpu() for i in range(len(source_names)) if i != drums_idx),
        torch.zeros_like(drums_tensor),
    )

    drums_np = drums_tensor.numpy().astype(np.float32)
    drumless_np = drumless_tensor.numpy().astype(np.float32)

    if target_device == "cuda" and torch.cuda.is_available():
        torch.cuda.empty_cache()

    if model_sr != sample_rate:
        drums_np = librosa.resample(
            drums_np, orig_sr=model_sr, target_sr=sample_rate, axis=-1
        ).astype(np.float32)
        drumless_np = librosa.resample(
            drumless_np, orig_sr=model_sr, target_sr=sample_rate, axis=-1
        ).astype(np.float32)

    return SeparatedStems(
        drums=drums_np,
        drumless=drumless_np,
        sample_rate=sample_rate,
        engine="htdemucs",
    )
