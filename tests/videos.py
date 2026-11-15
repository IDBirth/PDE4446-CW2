"""Synthetic test videos whose frames carry their own frame number.

Frame i shows i as a bar code: eight vertical stripes, white for a 1 bit and
black for a 0. The stripes survive scaling and lossy compression, so decoding
a cut or re-recorded video shows exactly which source frames it contains, and
whether any were dropped or repeated.
"""

import cv2
import numpy as np

N_BITS = 8
FPS = 30.0


def write_numbered_video(path, n_frames=40, size=(160, 120), fps=FPS):
    """Write a video whose frame i shows i as a bar code."""
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    assert writer.isOpened()
    stripe = size[0] // N_BITS
    for i in range(n_frames):
        frame = np.zeros((size[1], size[0], 3), np.uint8)
        for bit in range(N_BITS):
            if i >> bit & 1:
                frame[:, bit * stripe:(bit + 1) * stripe] = 255
        writer.write(frame)
    writer.release()
    return path


def read_number(frame):
    """Read the bar code: the brightness at the middle of each stripe."""
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    stripe = grey.shape[1] / N_BITS
    row = grey[grey.shape[0] // 2]
    return sum(1 << bit for bit in range(N_BITS)
               if row[int((bit + 0.5) * stripe)] > 128)


def frame_numbers(path):
    """Decode a video and return the frame number shown in each frame."""
    cap = cv2.VideoCapture(str(path))
    numbers = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        numbers.append(read_number(frame))
    cap.release()
    return numbers
