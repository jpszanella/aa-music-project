"""Fetch a subset of the Groove (GMD) or Expanded Groove (E-GMD) datasets, CC BY 4.0.

    python training/fetch_data.py {gmd,egmd} SPLIT DEST [--max-hours H] [--min-sec S] [--max-sec S]

Reads single files out of the remote zip with HTTP range requests, so the whole archive
(5 GB / 90 GB) is never downloaded.
"""

from __future__ import annotations

import argparse
import csv
import io
import random
import shutil
import urllib.request
import zipfile
from pathlib import Path

_BASE = "https://storage.googleapis.com/magentadata/datasets"
URLS = {
    "gmd": f"{_BASE}/groove/groove-v1.0.0.zip",
    "egmd": f"{_BASE}/e-gmd/v1.0.0/e-gmd-v1.0.0.zip",
}


class RemoteFile(io.RawIOBase):
    """Seekable read-only view of a URL that supports range requests."""

    def __init__(self, url: str) -> None:
        self.url, self.pos, self.start, self.buffer = url, 0, 0, b""
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD")) as head:
            self.size = int(head.headers["content-length"])

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset + (0, self.pos, self.size)[whence]
        return self.pos

    def read(self, n: int = -1) -> bytes:
        n = self.size - self.pos if n < 0 else min(n, self.size - self.pos)
        if n <= 0:
            return b""
        if not (self.start <= self.pos and self.pos + n <= self.start + len(self.buffer)):
            end = min(self.size, self.pos + max(n, 1 << 20)) - 1
            request = urllib.request.Request(
                self.url, headers={"Range": f"bytes={self.pos}-{end}"}
            )
            with urllib.request.urlopen(request, timeout=120) as response:
                self.buffer, self.start = response.read(), self.pos
        out = self.buffer[self.pos - self.start : self.pos - self.start + n]
        self.pos += len(out)
        return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=URLS)
    parser.add_argument("split", choices=["train", "validation", "test"])
    parser.add_argument("dest", type=Path)
    parser.add_argument("--max-hours", type=float, default=1.0)
    parser.add_argument("--min-sec", type=float, default=2.0)
    parser.add_argument("--max-sec", type=float, default=900.0)
    args = parser.parse_args()

    archive = zipfile.ZipFile(RemoteFile(URLS[args.dataset]))
    names = set(archive.namelist())
    index = next(n for n in names if n.endswith(".csv") and ("info" in n or "e-gmd" in n))
    prefix = index.rsplit("/", 1)[0] + "/" if "/" in index else ""
    rows = [
        r
        for r in csv.DictReader(io.TextIOWrapper(archive.open(index), "utf-8"))
        if r["split"] == args.split
        and prefix + r["audio_filename"] in names
        and args.min_sec <= float(r["duration"]) <= args.max_sec
    ]
    random.Random(0).shuffle(rows)

    args.dest.mkdir(parents=True, exist_ok=True)
    seconds = 0.0
    for i, row in enumerate(rows):
        if seconds >= args.max_hours * 3600:
            break
        seconds += float(row["duration"])
        for key, suffix in (("audio_filename", ".wav"), ("midi_filename", ".mid")):
            # Files get local names: paths inside the archive are never used on disk.
            with archive.open(prefix + row[key]) as src, open(
                args.dest / f"{i:05d}{suffix}", "wb"
            ) as out:
                shutil.copyfileobj(src, out)
    print(f"{seconds / 3600:.2f} h in {args.dest}")


if __name__ == "__main__":
    main()
