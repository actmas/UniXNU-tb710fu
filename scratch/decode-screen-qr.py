"""Decode the QR code the UEFI puts on screen to carry kernel output.

The tablet exposes no CDC in the current failures, but the screen shows a QR
rectangle plus a CRPT-QR-LOG line, which is the fallback log channel the loader
uses when the serial port is not available. Reading it is the only way to see what
the kernel said before it stopped.

cv2 is available here; pyzbar and zbarimg are not, so cv2.QRCodeDetector is used.
The photo is a hand-held shot of a rotated screen, so the frames are tried as-is
and with a few rotations, and on a contrast-stretched grayscale copy.
"""
import sys
from pathlib import Path

import cv2
import numpy as np

DEFAULT = Path(r'C:\Users\baiti\Downloads\AA_1795915204753.jpg')


def variants(img):
    """Yield (label, image) attempts, cheapest first."""
    yield 'as-is', img
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    v = hsv[:, :, 2]
    lo, hi = np.percentile(v, (5, 95))
    if hi > lo:
        stretched = np.clip((v.astype(np.float32) - lo) * (255.0 / (hi - lo)),
                            0, 255).astype(np.uint8)
        yield 'v-stretch', stretched
        yield 'v-stretch-otsu', cv2.threshold(
            stretched, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    yield 'gray-equalize', cv2.equalizeHist(gray)
    yield 'invert', 255 - gray


def try_decode(img):
    detector = cv2.QRCodeDetector()
    for label, candidate in variants(img):
        for angle in (0, 90, 180, 270):
            if angle:
                rotated = np.rot90(candidate, k=angle // 90).copy()
            else:
                rotated = candidate
            try:
                data, points, _ = detector.detectAndDecode(rotated)
            except cv2.error:
                continue
            if data:
                return label, angle, data, points
    return None


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    if not path.is_file():
        raise SystemExit(f'{path}: not found')
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise SystemExit(f'{path}: cv2 could not read it')
    print(f'{path.name}: {img.shape[1]}x{img.shape[0]}')

    result = try_decode(img)
    if not result:
        # A QR occupying a corner may decode better after an upscale.
        bigger = cv2.resize(img, None, fx=1.6, fy=1.6,
                            interpolation=cv2.INTER_CUBIC)
        result = try_decode(bigger)
    if not result:
        print('no QR payload decoded from this frame')
        return 1

    label, angle, data, points = result
    print(f'decoded via {label}, rotation {angle}deg')
    print(f'payload {len(data)} chars:')
    print(data)
    return 0


if __name__ == '__main__':
    sys.exit(main())
