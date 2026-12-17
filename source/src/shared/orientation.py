"""Which way a first OCR pass says the text is lying."""
import re

import numpy as np

MARKERS = ("GVW", "GAW", "PNEU", "TIRE", "MFD", "MFG", "CERTIFICATION", "SAFETY")


def _baseline(box):
    """The long edge of a text box, in image coordinates (y grows downward)."""
    pts = np.asarray(box, dtype=float)
    if pts.ndim != 2 or pts.shape[0] < 4 or pts.shape[1] < 2:
        return None
    across = pts[1] - pts[0]
    down = pts[3] - pts[0]
    if np.hypot(down[0], down[1]) > np.hypot(across[0], across[1]):
        return down
    if np.hypot(across[0], across[1]) == 0:
        return None
    return across


def _vote(box):
    """'ccw' or 'cw' when the baseline is vertical, else None.

    A baseline that points down is stood up by turning the image
    counter-clockwise. A baseline that points up needs a clockwise turn.
    """
    vector = _baseline(box)
    if vector is None:
        return None
    angle = float(np.degrees(np.arctan2(vector[1], vector[0])))
    if 45 <= angle <= 135:
        return "ccw"
    if -135 <= angle <= -45:
        return "cw"
    return None


def suggested_turn(lines):
    """The quarter turn the first read's boxes agree on. Defaults to counter-clockwise."""
    votes = {"ccw": 0.0, "cw": 0.0}
    for box, text, score in lines or []:
        turn = _vote(box)
        if turn:
            votes[turn] += max(len(str(text)), 1) * float(score)
    if votes["ccw"] == 0 and votes["cw"] == 0:
        return "ccw"
    return "ccw" if votes["ccw"] >= votes["cw"] else "cw"


def other_turn(turn):
    return "cw" if turn == "ccw" else "ccw"


def looks_like_door_label(lines):
    """A certification sticker: sideways print, or the words printed on a door jamb.

    One wide plate line does not qualify. The sideways VIN check uses this so a
    windshield or wheel photo is not read again just because it follows a plate.
    """
    rows = list(lines or [])
    if not rows:
        return False
    tall = 0
    words = []
    for box, text, score in rows:
        pts = np.asarray(box, dtype=float)
        if pts.ndim != 2 or pts.shape[1] < 2:
            continue
        width, height = np.ptp(pts, axis=0)
        tall += height > width
        words.append(re.sub(r"[^A-Z0-9]", "", str(text).upper()))
    if tall * 2 > len(rows):
        return True
    return any(any(mark in word for mark in MARKERS) for word in words)
