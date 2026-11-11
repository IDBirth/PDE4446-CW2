"""Synthetic camera images with known object positions, for detector tests."""

import cv2
import numpy as np

TENNIS_BGR = (0, 230, 200)       # optic yellow-green, hue about 34 in OpenCV units


def make_background(width=640, height=480, seed=0, clutter=True):
    """Grey noisy background, optionally with coloured clutter that is not yellow."""
    rng = np.random.default_rng(seed)
    image = rng.normal(110, 25, (height, width, 3)).clip(0, 255).astype(np.uint8)
    if not clutter:
        return image
    cv2.rectangle(image, (30, 300), (150, 420), (200, 80, 30), -1)        # blue box
    cv2.circle(image, (560, 90), 40, (90, 120, 200), -1)                 # skin-tone disc
    cv2.rectangle(image, (480, 380), (620, 460), (40, 40, 180), -1)       # red box
    return image


def draw_ball(image, centre, radius, colour=TENNIS_BGR, seam=True):
    """Draw a shaded ball with a white seam and a specular highlight."""
    cx, cy = centre
    h, w = image.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    inside = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius ** 2
    # Darker towards the lower right, as if lit from the upper left.
    shade = 1.0 - 0.3 * np.clip(((xx - cx) + (yy - cy)) / (2 * radius) + 0.5, 0, 1)
    for c in range(3):
        channel = image[:, :, c]
        channel[inside] = (colour[c] * shade[inside]).astype(np.uint8)
    if seam:
        cv2.ellipse(image, (int(cx - radius * 0.4), int(cy)), (int(radius * 0.8), radius),
                    0, -60, 60, (235, 235, 235), 3, cv2.LINE_AA)
    cv2.circle(image, (int(cx - radius * 0.35), int(cy - radius * 0.35)),
               max(2, radius // 6), (250, 250, 250), -1)                # highlight
    return image

