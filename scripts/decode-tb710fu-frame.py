#!/usr/bin/env python3
"""Decode a TB710FU CDC frame readback log into paired RGB PNG thumbnails."""

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import re
import struct
import zlib


WIDTH, HEIGHT = 120, 75
SIDES = ("src", "dst")
IDENTITY_FIELDS = ("id", "us", "format", "source_w", "source_h")
STATUS = re.compile(r"\bTB710FU FRAME status\s+(.*)")
STATUS_FIELD = re.compile(r"\b([a-z][a-z0-9_]*)=(\S+)")
ROW = re.compile(r"\bTB710FU FRAME row id=([0-9]{1,10}) side=(src|dst) y=([0-9]{1,2}) "
                 rf"data=([0-9a-fA-F]{{{WIDTH * 4}}})(?=\s|$)")


@dataclass
class Capture:
    frame_id: int
    identity: tuple[str, ...]
    rows: dict[str, dict[int, bytes]] = field(default_factory=lambda: {side: {} for side in SIDES})
    conflict: tuple[str, int] | None = None

    def add_row(self, side: str, index: int, data: bytes) -> None:
        first = self.rows[side].setdefault(index, data)
        if first != data and self.conflict is None:
            self.conflict = (side, index)

    def require_complete(self) -> None:
        if self.conflict is not None:
            side, index = self.conflict
            raise ValueError(f"frame {self.frame_id} has conflicting copies of {side} row {index}")
        counts = {side: len(self.rows[side]) for side in SIDES}
        if any(count != HEIGHT for count in counts.values()):
            raise ValueError(f"frame {self.frame_id} is incomplete "
                             f"(src {counts['src']}/{HEIGHT}, dst {counts['dst']}/{HEIGHT})")


def read_capture(log: Path, wanted_id: int | None) -> Capture:
    with log.open("rb") as raw:
        bom = raw.read(2)
    encoding = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    capture = None
    selected = None
    with log.open(encoding=encoding, errors="replace") as lines:
        for line in lines:
            if status := STATUS.search(line):
                meta = dict(STATUS_FIELD.findall(status[1]))
                if meta.get("state") != "ready":
                    capture = None
                    continue
                try:
                    frame_id = int(meta["id"])
                    valid = (0 < frame_id <= 0xFFFFFFFF and int(meta["w"]) == WIDTH
                             and int(meta["h"]) == HEIGHT)
                except (KeyError, ValueError):
                    valid = False
                if not valid:
                    raise ValueError("invalid ready metadata in CDC log")
                # A repeated status can arrive between row reads. Optional
                # future fields do not distinguish captures.
                identity = tuple(meta.get(key, "") for key in IDENTITY_FIELDS)
                if capture is None or capture.identity != identity:
                    capture = Capture(frame_id, identity)
                    if wanted_id is None or wanted_id == frame_id:
                        selected = capture
                continue
            if capture is None or (row := ROW.search(line)) is None:
                continue
            frame_id, side, index, data = row.groups()
            index = int(index)
            if int(frame_id) == capture.frame_id and index < HEIGHT:
                capture.add_row(side, index, bytes.fromhex(data))
    if selected is None:
        suffix = f" for ID {wanted_id}" if wanted_id is not None else ""
        raise ValueError(f"no ready frame status found{suffix}")
    selected.require_complete()
    return selected


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def make_png(rows: dict[int, bytes]) -> bytes:
    raw = bytearray()
    for index in range(HEIGHT):
        raw.append(0)  # PNG unfiltered row
        for (word,) in struct.iter_unpack(">H", rows[index]):
            red, green, blue = word >> 11, (word >> 5) & 63, word & 31
            raw.extend(((red << 3) | (red >> 2), (green << 2) | (green >> 4),
                        (blue << 3) | (blue >> 2)))
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
            + png_chunk(b"IDAT", zlib.compress(raw)) + png_chunk(b"IEND", b""))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="saved CDC text log with the ready status and both sets of rows")
    parser.add_argument("--out-dir", type=Path, required=True, help="directory for frame-ID-src.png and frame-ID-dst.png")
    parser.add_argument("--id", type=int, help="select a capture ID (default: the last ready capture)")
    args = parser.parse_args()
    if args.id is not None and not 0 < args.id <= 0xFFFFFFFF:
        parser.error("--id must be between 1 and 4294967295")
    try:
        capture = read_capture(args.log, args.id)
        images = {side: make_png(capture.rows[side]) for side in SIDES}
        paths = {side: args.out_dir / f"frame-{capture.frame_id}-{side}.png" for side in SIDES}
        if args.log.resolve() in (path.resolve() for path in paths.values()):
            raise ValueError("an output path would overwrite the input log")
        args.out_dir.mkdir(parents=True, exist_ok=True)
        for side in SIDES:
            paths[side].write_bytes(images[side])
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    print(f"Frame {capture.frame_id} ({WIDTH}x{HEIGHT})")
    for side in SIDES:
        print(paths[side])


if __name__ == "__main__":
    main()
