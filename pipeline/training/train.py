"""Train the CRNN drum transcriber and export it to ONNX.

    python training/train.py OUT.onnx VALIDATION.npz TRAIN.npz [TRAIN.npz ...]

Needs torch and onnx, which are not runtime dependencies of aa-drums.
"""

from __future__ import annotations

import sys
import time

import numpy as np
import torch
from torch import nn

CROP = 600  # frames (6 s)
BATCH = 16
OUTPUTS = 11  # nine drum pieces, beat, downbeat
MAX_MINUTES = 75


class Net(nn.Module):
    def __init__(self) -> None:
        super().__init__()

        def block(i: int, o: int) -> list[nn.Module]:
            return [nn.Conv2d(i, o, 3, padding=1, bias=False), nn.BatchNorm2d(o), nn.ReLU()]

        self.conv = nn.Sequential(
            *block(1, 24), *block(24, 24), nn.MaxPool2d((1, 3)), nn.Dropout(0.15),
            *block(24, 48), *block(48, 48), nn.MaxPool2d((1, 4)), nn.Dropout(0.15),
        )
        self.project = nn.Sequential(nn.Linear(48 * 8, 128), nn.ReLU(), nn.Dropout(0.2))
        self.rnn = nn.GRU(128, 96, num_layers=2, batch_first=True, bidirectional=True, dropout=0.2)
        self.head = nn.Linear(192, OUTPUTS)

    def forward(self, x: torch.Tensor) -> torch.Tensor:  # (batch, frames, mels)
        x = self.conv(x.unsqueeze(1)).permute(0, 2, 1, 3).flatten(2)
        return self.head(self.rnn(self.project(x))[0])


class Exported(nn.Module):
    def __init__(self, net: Net) -> None:
        super().__init__()
        self.net = net

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        return torch.sigmoid(self.net(features))


class Data:
    def __init__(self, paths: list[str]) -> None:
        parts = [np.load(p) for p in paths]
        self.mel = np.concatenate([p["mel"] for p in parts])
        self.target = np.concatenate([p["target"] for p in parts])
        lengths = np.concatenate([p["length"] for p in parts])
        self.has_grid = np.concatenate([p["has_grid"] for p in parts])
        self.start = np.concatenate([[0], np.cumsum(lengths)[:-1]])
        self.length = lengths
        # Loudness reference per clip, as in `features.compress`.
        self.ref = np.array(
            [np.percentile(self.mel[s : s + n].max(axis=1).astype(np.float32), 95)
             for s, n in zip(self.start, lengths, strict=True)]
        )
        # Sample clips by duration, favouring those with rare pieces (toms, cymbals, open hat).
        present = np.array(
            [(self.target[s : s + n, :9] == 2).any(axis=0)
             for s, n in zip(self.start, lengths, strict=True)]
        )
        rarity = 1.0 / np.maximum(present.mean(axis=0), 0.02)
        weight = lengths * (1.0 + (present * np.sqrt(rarity)).sum(axis=1) / 3.0)
        self.weight = weight / weight.sum()

    def batch(self, rng: np.random.Generator):
        x = np.zeros((BATCH, CROP, 96), np.float32)
        y = np.zeros((BATCH, CROP, OUTPUTS), np.float32)
        m = np.zeros((BATCH, CROP, OUTPUTS), np.float32)
        for b, clip in enumerate(rng.choice(len(self.length), BATCH, p=self.weight)):
            n = min(CROP, self.length[clip])
            s = self.start[clip] + rng.integers(0, self.length[clip] - n + 1)
            mel = self.mel[s : s + n].astype(np.float32) / max(self.ref[clip], 1e-10)
            mel = augment(mel, rng)
            x[b, :n] = np.log1p(1000.0 * mel) / 7.0
            y[b, :n] = self.target[s : s + n] / 2.0
            m[b, :n, :9] = 1.0
            m[b, :n, 9:] = float(self.has_grid[clip])
        return torch.from_numpy(x), torch.from_numpy(y), torch.from_numpy(m)


def augment(mel: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Vary kit timbre, level, noise and add tonal accompaniment (all in mel power)."""
    n, bands = mel.shape
    curve = np.interp(np.arange(bands), np.linspace(0, bands - 1, 6), rng.uniform(-8, 8, 6))
    mel = mel * (10.0 ** (curve / 10.0)).astype(np.float32) * float(10.0 ** rng.uniform(-0.5, 0.5))
    shift = int(rng.integers(-2, 3))
    mel = np.roll(mel, shift, axis=1)
    if rng.random() < 0.5:  # held notes: a few horizontal stripes changing every beat or so
        step = int(rng.integers(30, 80))
        notes = np.zeros((n, bands), np.float32)
        level = 10.0 ** rng.uniform(-3.5, -1.0)
        for start in range(0, n, step):
            for band in rng.integers(2, 70, size=4):
                notes[start : start + step, band : band + 2] += level * rng.uniform(0.3, 1.0)
        mel = mel + notes
    if rng.random() < 0.5:
        mel = mel + (10.0 ** rng.uniform(-5.0, -2.5)) * rng.random((n, bands)).astype(np.float32)
    return mel


def main(out: str, validation: str, *train_paths: str) -> None:
    torch.set_num_threads(4)
    torch.manual_seed(0)
    rng = np.random.default_rng(0)
    train, val = Data(list(train_paths)), Data([validation])
    val_batches = [val.batch(np.random.default_rng(100 + i)) for i in range(6)]
    net = Net()
    optimizer = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=0.01)
    pos_weight = torch.tensor([3.0] * 11)
    loss_fn = nn.BCEWithLogitsLoss(reduction="none", pos_weight=pos_weight)

    def loss_of(batch) -> torch.Tensor:
        x, y, m = batch
        return (loss_fn(net(x), y) * m).sum() / m.sum()

    best, started, step, running = 1e9, time.time(), 0, 0.0
    while (elapsed := (time.time() - started) / 60) < MAX_MINUTES:
        for group in optimizer.param_groups:  # warm up, then cosine decay over the time budget
            warm = min(1.0, (step + 1) / 100)
            cosine = 0.5 * (1 + np.cos(np.pi * elapsed / MAX_MINUTES))
            group["lr"] = 2e-3 * warm * (0.05 + 0.95 * cosine)
        net.train()
        optimizer.zero_grad()
        loss = loss_of(train.batch(rng))
        loss.backward()
        nn.utils.clip_grad_norm_(net.parameters(), 3.0)
        optimizer.step()
        running += float(loss)
        step += 1
        if step % 100 == 0:
            net.eval()
            with torch.no_grad():
                score = float(np.mean([float(loss_of(b)) for b in val_batches]))
            mean = running / 100
            print(f"step {step} min {elapsed:.1f} train {mean:.4f} val {score:.4f}", flush=True)
            running = 0.0
            torch.save(net.state_dict(), out + ".last.pt")
            if score < best:
                best = score
                torch.save(net.state_dict(), out + ".pt")
                export(net, out)


def export(net: Net, out: str) -> None:
    net.eval()
    torch.onnx.export(
        Exported(net).eval(),
        torch.zeros(1, 200, 96),
        out,
        input_names=["features"],
        output_names=["activations"],
        dynamic_axes={"features": {1: "frames"}, "activations": {1: "frames"}},
        opset_version=17,
        dynamo=False,
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
