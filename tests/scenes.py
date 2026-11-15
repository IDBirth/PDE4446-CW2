"""Synthetic camera images with known object positions, for detector tests."""

import cv2
import numpy as np

PING_PONG_BGR = (20, 110, 245)   # orange: OpenCV HSV about (12, 234, 245)
TENNIS_BGR = (0, 230, 200)       # optic yellow-green: hue about 34
SKIN_TAN_BGR = (80, 120, 176)    # same hue as orange, but S about 139
SKIN_MEDIUM_BGR = (103, 134, 198)
SKIN_DARK_BGR = (36, 85, 141)    # S about 190, close to the ball; V about 141


def make_background(width=640, height=480, seed=0, clutter=True):
    """Grey noisy background, optionally with coloured clutter.

    The clutter includes a skin-tone disc (orange hue, low saturation) and a
    red box, which are deliberate near-misses for the orange-ball profile.
    """
    rng = np.random.default_rng(seed)
    image = rng.normal(110, 25, (height, width, 3)).clip(0, 255).astype(np.uint8)
    if not clutter:
        return image
    cv2.rectangle(image, (30, 300), (150, 420), (200, 80, 30), -1)        # blue box
    cv2.circle(image, (560, 90), 40, (90, 120, 200), -1)                 # skin-tone disc
    cv2.rectangle(image, (480, 380), (620, 460), (40, 40, 180), -1)       # red box
    return image


def draw_ball(image, centre, radius, colour=PING_PONG_BGR, seam=False, logo=True):
    """Draw a shaded ball with a specular highlight.

    seam: a white curved seam, as on a tennis ball.
    logo: a small dark printed mark, as on a ping-pong ball.
    """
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
    if logo:
        r = max(2, radius // 5)
        cv2.rectangle(image, (int(cx + radius * 0.1), int(cy - r // 2)),
                      (int(cx + radius * 0.1) + 2 * r, int(cy + r // 2)), (30, 30, 30), -1)
    cv2.circle(image, (int(cx - radius * 0.35), int(cy - radius * 0.35)),
               max(2, radius // 6), (250, 250, 250), -1)                # highlight
    return image


def draw_hand(image, ball_centre, ball_radius, colour=SKIN_TAN_BGR):
    """Draw a palm below the ball and two fingers overlapping its lower edge."""
    cx, cy = ball_centre
    r = ball_radius
    cv2.ellipse(image, (int(cx), int(cy + 2.2 * r)), (int(1.6 * r), int(1.2 * r)),
                0, 0, 360, colour, -1)                                       # palm
    for dx in (-0.6, 0.5):                                                   # fingers
        cv2.ellipse(image, (int(cx + dx * r), int(cy + 0.9 * r)), (int(0.3 * r), int(0.8 * r)),
                    0, 0, 360, colour, -1)
    return image
