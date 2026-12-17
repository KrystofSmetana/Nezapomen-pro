"""Programmatic icon (.ico) and sound (.wav) asset generation."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path


def _assets_dir(base_dir: Path | None = None) -> Path:
    root = base_dir if base_dir is not None else Path(__file__).resolve().parent.parent / "data" / "assets"
    root.mkdir(parents=True, exist_ok=True)
    return root


def ensure_icon(base_dir: Path | None = None) -> Path:
    """Create a 32x32 32-bit BGRA Windows .ico file if missing and return its path."""
    path = _assets_dir(base_dir) / "nezapomen.ico"
    if path.exists():
        return path

    size = 32
    pixels = bytearray(size * size * 4)

    cx, cy = 15.5, 15.5
    for y in range(size):
        for x in range(size):
            idx = (y * size + x) * 4
            dx = x - cx
            dy = y - cy
            dist = math.hypot(dx, dy)

            # Rounded badge background (deep indigo -> bright blue gradient)
            if dist <= 14.5:
                t = (x + y) / (2.0 * (size - 1))
                r = int(45 + 30 * t)
                g = int(105 + 65 * t)
                b = int(225 + 25 * t)
                a = 255
                if dist > 13.5:
                    a = max(0, min(255, int((14.5 - dist) * 255)))
            else:
                r, g, b, a = 0, 0, 0, 0

            # Draw crisp white bell silhouette inside the badge
            # Bell dome + flared skirt + clapper
            in_bell = False
            if 7 <= y <= 19:
                # Dome top: y from 7 to 13
                if y < 13:
                    half_w = 5.2 * math.sqrt(max(0.0, 1.0 - ((13 - y) / 6.2) ** 2))
                else:
                    # Flared skirt: y from 13 to 19
                    half_w = 5.2 + (y - 13) * 0.55
                if abs(x - cx) <= half_w:
                    in_bell = True
            elif y == 20 and abs(x - cx) <= 8.5:
                in_bell = True
            elif 21 <= y <= 23 and math.hypot(x - cx, y - 21.3) <= 2.3:
                in_bell = True

            if in_bell and a > 0:
                r, g, b, a = 248, 250, 255, 255

            # Small amber notification dot at top-right
            dot_dist = math.hypot(x - 23.0, y - 8.0)
            if dot_dist <= 3.6:
                r, g, b, a = 255, 196, 46, 255

            # ICO DIB stores rows bottom-to-top in BGRA order
            pixels[idx] = b
            pixels[idx + 1] = g
            pixels[idx + 2] = r
            pixels[idx + 3] = a

    # Flip rows vertically for Windows DIB bottom-up layout
    row_bytes = size * 4
    dib_pixels = bytearray()
    for y in range(size - 1, -1, -1):
        start = y * row_bytes
        dib_pixels.extend(pixels[start : start + row_bytes])

    # 1-bit AND mask (all zeros since alpha channel handles transparency), padded to 4 bytes per row
    and_mask = b"\x00" * (size * 4)

    bi_header = struct.pack(
        "<IIIHHIIIIII",
        40,              # biSize
        size,            # biWidth
        size * 2,        # biHeight (XOR + AND masks)
        1,               # biPlanes
        32,              # biBitCount
        0,               # biCompression (BI_RGB)
        len(dib_pixels) + len(and_mask),
        0,
        0,
        0,
        0,
    )
    image_data = bi_header + bytes(dib_pixels) + and_mask

    ico_header = struct.pack("<HHH", 0, 1, 1)  # reserved=0, type=1 (icon), count=1
    ico_entry = struct.pack(
        "<BBBBHHII",
        size,            # width
        size,            # height
        0,               # color count
        0,               # reserved
        1,               # planes
        32,              # bit count
        len(image_data), # bytes in res
        6 + 16,          # offset
    )
    path.write_bytes(ico_header + ico_entry + image_data)
    return path


def _write_chime_wav(path: Path, notes: list[tuple[float, float, float]]) -> Path:
    """Synthesize a clean 16-bit PCM WAV chime from (freq_hz, start_s, dur_s) tuples."""
    sample_rate = 44100
    total_dur = max(start + dur for _, start, dur in notes) + 0.05
    total_samples = int(sample_rate * total_dur)
    buf = [0.0] * total_samples

    for freq, start_s, dur_s in notes:
        start_idx = int(start_s * sample_rate)
        n_samples = int(dur_s * sample_rate)
        for i in range(n_samples):
            idx = start_idx + i
            if idx >= total_samples:
                break
            t = i / sample_rate
            attack = min(1.0, t / 0.015)
            decay = math.exp(-4.5 * t / dur_s)
            env = attack * decay
            # Fundamental + soft 2nd harmonic for a warm bell chime
            sample = 0.78 * math.sin(2.0 * math.pi * freq * t) + 0.22 * math.sin(
                2.0 * math.pi * (freq * 2.0) * t
            )
            buf[idx] += 0.35 * env * sample

    pcm = bytearray()
    for val in buf:
        clamped = max(-0.98, min(0.98, val))
        pcm.extend(struct.pack("<h", int(clamped * 32767)))

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))
    return path


def ensure_sounds(base_dir: Path | None = None) -> tuple[Path, Path]:
    """Ensure normal and urgent notification WAV files exist, returning (normal, urgent)."""
    assets = _assets_dir(base_dir)
    normal_path = assets / "chime_normal.wav"
    urgent_path = assets / "chime_urgent.wav"

    if not normal_path.exists():
        # Warm rising triad: C6 -> E6 -> G6
        _write_chime_wav(
            normal_path,
            [
                (1046.50, 0.00, 0.32),
                (1318.51, 0.11, 0.38),
                (1567.98, 0.22, 0.55),
            ],
        )

    if not urgent_path.exists():
        # Bright double chime for urgent reminders
        _write_chime_wav(
            urgent_path,
            [
                (1174.66, 0.00, 0.25),
                (1567.98, 0.09, 0.30),
                (1174.66, 0.34, 0.25),
                (1567.98, 0.43, 0.48),
            ],
        )

    return normal_path, urgent_path
