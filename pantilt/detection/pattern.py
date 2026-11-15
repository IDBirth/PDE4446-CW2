"""Pattern-ball detector, used for Object B (the football-pattern stress ball).

Why not colour: the ball is white with black patches. Neither colour picks it
out of a scene. Near the camera an over-exposed hand is as white as the ball,
the wall's highlights are white, and cables, hair and a phone are black. What
only the ball has is the pattern: small, compact black patches, each
completely surrounded by white, a few of them together on a round outline.
This detector looks for exactly that, with plain image processing (about
5 ms a frame, no neural network).

Pipeline for each frame:

1. Patches. Pixels clearly darker than their surroundings (an adaptive
   threshold on brightness, so a near, over-exposed ball's grey patches still
   count) are grouped into blobs. A blob is kept if it is compact (not a line
   such as a cable, not ragged) and the ring around it is mostly white:
   colourless, much brighter than the patch, and not dark. The ring's width
   grows with the patch, so a camera lens's thin bright rim inside a black
   phone does not count. An orange ball's printed logo fails because the ring
   is coloured.
2. Groups. Patches closer than ``group_scale`` times their combined radii
   form a group (neighbouring pentagons on a football are about 2.2 times
   their size apart, more towards the edge). A detection needs ``min_group`` patches. One dark spot
   ringed by white (an eye, a logo, a lens) is not enough.
3. Outline. The patches give a rough circle: their weighted centre, and a
   radius reaching just past the outermost one. From that centre, rays look
   for the rim. Along each ray it is the biggest brightness step with white
   on the inner side and background, not another patch, on the outer side.
   Against a grey wall the rim is clear; against a white desk it is faint,
   and the ball is often missed there. A robust circle fit (RANSAC: the
   circle most rim points agree on) ignores rays that ran into something
   else. The circle must
   agree with the patches' sizes and contain at least two of them; patches
   off it (a dark crease on a finger) are simply not part of the ball.
4. Memory. For ``hold_frames`` frames after a detection from a group, a
   single patch near the last position is enough. A far ball's patches are
   only 1-2 px across, and usually only one survives. Detections made this
   way do not restart the count.

The detector keeps that memory between calls; call :meth:`reset` when
switching to an unrelated video.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import cv2
import numpy as np

from pantilt.config import PatternProfile
from pantilt.detection.base import Detection, DetectionResult

BLUE, RED, YELLOW = (230, 120, 0), (0, 0, 255), (0, 220, 255)
# Search radius for the memory, beyond the ball's own size: about how far a
# hand-moved ball travels in one frame at 1 m.
HOLD_SPEED_PX = 30
# When the memory finds a patch but no outline, it reports the ball at the
# patch with its last size, but only for a small, far ball, where any patch
# is close to the centre. On a near ball one patch can sit by the edge.
FALLBACK_MAX_RADIUS = 12


def _disc(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


@dataclass
class Patch:
    """A black patch ringed by white."""

    x: float
    y: float
    r: float            # radius of a disc of the same area
    v: float            # median brightness of the patch
    white_v: float      # median brightness of the white ring around it
    label: int          # its id in the patch label image


def circle_through(points: np.ndarray) -> tuple[float, float, float]:
    """Least-squares circle through points (the algebraic Kasa fit)."""
    x, y = points[:, 0], points[:, 1]
    a = np.stack([x, y, np.ones_like(x)], axis=1)
    (p, q, c), *_ = np.linalg.lstsq(a, x ** 2 + y ** 2, rcond=None)
    cx, cy = p / 2, q / 2
    return cx, cy, math.sqrt(max(c + cx ** 2 + cy ** 2, 0.0))


def rim_tolerance(r: float) -> float:
    """How far a rim point may be from the circle and still agree with it."""
    return 1.5 + 0.08 * r


def ransac_circle(points: np.ndarray, rng: np.random.Generator, max_r: float,
                  iters: int = 60):
    """The circle most points agree on: (cx, cy, r, agreeing share, agreeing mask).

    Candidate circles bigger than ``max_r`` are skipped: three nearly
    collinear points give a huge circle, and with a tolerance that grows with
    the radius, every point would seem to agree with it. The share is
    measured again on the final, refitted circle.
    """
    n = len(points)
    if n < 5:
        return None
    best_mask = None
    for _ in range(iters):
        idx = rng.choice(n, 3, replace=False)
        try:
            cx, cy, r = circle_through(points[idx])
        except np.linalg.LinAlgError:
            continue
        if not 0 < r <= max_r:
            continue
        mask = np.abs(np.hypot(points[:, 0] - cx, points[:, 1] - cy) - r) <= rim_tolerance(r)
        if best_mask is None or mask.sum() > best_mask.sum():
            best_mask = mask
    if best_mask is None or best_mask.sum() < 5:
        return None
    cx, cy, r = circle_through(points[best_mask])          # refit on the agreeing points
    final = np.abs(np.hypot(points[:, 0] - cx, points[:, 1] - cy) - r) <= rim_tolerance(r)
    if final.sum() < 5 or r > max_r:
        return None
    return cx, cy, r, float(final.mean()), final


class PatternBallDetector:
    """Find a round ball with black patches on white (see the module docstring)."""

    def __init__(self, profile: PatternProfile) -> None:
        self.profile = profile
        self.reset()

    def reset(self) -> None:
        self._last: tuple[float, float, float] | None = None   # cx, cy, r
        self._since_group = 0
        self._rng = np.random.default_rng(0)

    # ---------------------------------------------------------------- patches
    def find_patches(self, v: np.ndarray, s: np.ndarray):
        """Black patches ringed by white, and the label image of dark blobs."""
        p = self.profile
        dark = cv2.adaptiveThreshold(v, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV,
                                     p.block_px | 1, p.darker)
        count, labels, stats, centres = cv2.connectedComponentsWithStats(dark)
        h, w = v.shape
        patches: list[Patch] = []
        for i in range(1, count):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if not p.min_patch_px <= area <= p.max_patch_px:
                continue
            r = math.sqrt(area / math.pi)
            ring_w = max(2, int(round(0.6 * r)))
            x, y, bw, bh = (int(c) for c in stats[i, :4])
            pad = ring_w + 2
            x0, y0 = max(0, x - pad), max(0, y - pad)
            x1, y1 = min(w, x + bw + pad), min(h, y + bh + pad)
            blob = (labels[y0:y1, x0:x1] == i).astype(np.uint8)
            contours, _ = cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            hull = cv2.contourArea(cv2.convexHull(contours[0]))
            (_, _), (rw, rh), _ = cv2.minAreaRect(contours[0])
            if hull > 0 and area / max(hull, area) < p.min_solidity:
                continue                                     # ragged
            if max(rw, rh) > p.max_aspect * max(1.0, min(rw, rh)):
                continue                                     # a line
            ring = (cv2.dilate(blob, _disc(ring_w)) - blob) > 0
            patch_v = float(np.median(v[y0:y1, x0:x1][blob > 0]))
            ring_v, ring_s = v[y0:y1, x0:x1][ring], s[y0:y1, x0:x1][ring]
            white = ((ring_s < p.white_max_s) & (ring_v >= patch_v + p.white_contrast)
                     & (ring_v >= p.white_min_v))
            if white.mean() >= p.ring_white_frac:
                patches.append(Patch(float(centres[i][0]), float(centres[i][1]), r, patch_v,
                                     float(np.median(ring_v[white])), i))
        return patches, labels, dark

    def group(self, patches: list[Patch]) -> list[list[Patch]]:
        """Patches closer than group_scale times their combined radii, together."""
        n = len(patches)
        parent = list(range(n))

        def root(a: int) -> int:
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for i in range(n):
            for j in range(i + 1, n):
                a, b = patches[i], patches[j]
                if math.hypot(a.x - b.x, a.y - b.y) <= self.profile.group_scale * (a.r + b.r) + 2:
                    parent[root(i)] = root(j)
        groups: dict[int, list[Patch]] = {}
        for i in range(n):
            groups.setdefault(root(i), []).append(patches[i])
        return list(groups.values())

    # ---------------------------------------------------------------- outline
    def outline(self, v: np.ndarray, s: np.ndarray, patch_mask: np.ndarray,
                group: list[Patch], min_inside: int):
        """Fit the ball's circle around a group of patches, or None.

        ``patch_mask`` marks every accepted patch. A step from white into a
        patch is a patch's edge, not the ball's rim, so it is skipped.
        Returns (cx, cy, r, inlier share, rim points).
        """
        p = self.profile
        h, w = v.shape
        weights = np.array([g.r ** 2 for g in group])
        cx0 = float(np.dot([g.x for g in group], weights) / weights.sum())
        cy0 = float(np.dot([g.y for g in group], weights) / weights.sum())
        rp = max(g.r for g in group)
        reach = max(math.hypot(g.x - cx0, g.y - cy0) + g.r for g in group)
        r0 = max(reach / 0.75, 2.5 * rp)                    # rough ball radius
        white_v = float(np.median([g.white_v for g in group]))

        # Sample brightness and saturation along every ray at once.
        angles = np.linspace(0, 2 * math.pi, p.rays, endpoint=False)
        radii = np.arange(max(1.0, 0.5 * r0), 2.0 * r0 + 3)
        if len(radii) < 6:
            return None
        xs = np.rint(cx0 + np.cos(angles)[:, None] * radii).astype(int)
        ys = np.rint(cy0 + np.sin(angles)[:, None] * radii).astype(int)
        inside = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
        xs_c, ys_c = np.clip(xs, 0, w - 1), np.clip(ys, 0, h - 1)
        prof = v[ys_c, xs_c].astype(np.float32)
        sat = s[ys_c, xs_c]
        on_patch = patch_mask[ys_c, xs_c] > 0
        # Step at sample j: the two samples before it against the two at and after it.
        inner = (prof[:, :-3] + prof[:, 1:-2]) / 2
        outer = (prof[:, 2:-1] + prof[:, 3:]) / 2
        inner_white = ((np.maximum(sat[:, :-3], sat[:, 1:-2]) < p.white_max_s)
                       & (inner >= 0.8 * white_v))
        outer_on_patch = on_patch[:, 2:-1] | on_patch[:, 3:]
        valid = inside[:, :-3] & inside[:, 3:] & inner_white & ~outer_on_patch
        steps = np.where(valid, np.abs(inner - outer), 0.0)
        best = steps.argmax(axis=1)
        keep = steps[np.arange(p.rays), best] >= p.min_rim_step
        if keep.sum() < 8:
            return None
        rim_r = radii[best[keep] + 2]
        rim = np.stack([cx0 + np.cos(angles[keep]) * rim_r,
                        cy0 + np.sin(angles[keep]) * rim_r], axis=1)
        fit = ransac_circle(rim, self._rng, max_r=float(radii[-1]))
        if fit is None:
            return None
        cx, cy, r, inliers, mask = fit
        if inliers < p.min_inliers or not (1.5 * rp <= r <= 10 * rp + 10):
            return None
        if not 0.6 * r0 <= r <= 1.6 * r0:
            return None
        # Patches off the circle (a dark crease on a finger) are not part of it.
        on_ball = sum(math.hypot(g.x - cx, g.y - cy) <= r + 0.5 * g.r for g in group)
        if on_ball < min_inside:
            return None
        return cx, cy, r, inliers, rim[mask]

    # ---------------------------------------------------------------- detect
    def detect(self, frame_bgr: np.ndarray) -> DetectionResult:
        """Detect the ball in one BGR frame."""
        start = time.perf_counter()
        p = self.profile
        k = p.blur_ksize
        image = cv2.GaussianBlur(frame_bgr, (k | 1, k | 1), 0) if k and k > 1 else frame_bgr
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        v, s = hsv[..., 2], hsv[..., 1]
        patches, labels, dark = self.find_patches(v, s)
        patch_mask = np.isin(labels, [g.label for g in patches]).astype(np.uint8)
        # Grown by 2 px for the rim search: a patch's soft, blurred edge is
        # grey, not dark enough to be in the patch, but it is still not the rim.
        near_patch = cv2.dilate(patch_mask, _disc(2))

        found = []                                   # (detection, rim points, from a group?)
        for group in self.group(patches):
            if len(group) >= p.min_group:
                fit = self.outline(v, s, near_patch, group, min_inside=min(2, p.min_group))
                if fit:
                    found.append((self._detection(*fit[:4]), fit[4], True))
        if not found and self._last is not None and self._since_group < p.hold_frames:
            lx, ly, lr = self._last
            for patch in patches:
                if math.hypot(patch.x - lx, patch.y - ly) > 1.5 * lr + HOLD_SPEED_PX:
                    continue
                fit = self.outline(v, s, near_patch, [patch], min_inside=1)
                if fit and 0.6 * lr <= fit[2] <= 1.6 * lr:
                    found.append((self._detection(*fit[:4]), fit[4], False))
                elif fit is None and lr <= FALLBACK_MAX_RADIUS:
                    # No rim found on a far, blurred ball: keep the last size.
                    found.append((self._detection(patch.x, patch.y, lr, 0.2), None, False))

        found.sort(key=lambda f: (f[0].confidence, f[0].area), reverse=True)
        best = found[0][0] if found else None
        if best is not None:
            self._last = (best.cx, best.cy, best.radius)
            self._since_group = 0 if found[0][2] else self._since_group + 1
        else:
            self._since_group += 1

        debug = (frame_bgr * 0.4).astype(np.uint8)
        debug[dark > 0] = BLUE
        debug[patch_mask > 0] = RED
        if found and found[0][1] is not None:
            for x, y in found[0][1]:
                cv2.circle(debug, (int(x), int(y)), 2, YELLOW, -1)
        return DetectionResult(
            best=best,
            candidates=[f[0] for f in found],
            mask=debug,
            elapsed_ms=(time.perf_counter() - start) * 1000.0,
        )

    def _detection(self, cx: float, cy: float, r: float, confidence: float) -> Detection:
        return Detection(
            cx=cx, cy=cy,
            bbox=(int(cx - r), int(cy - r), int(2 * r), int(2 * r)),
            area=math.pi * r * r,
            confidence=confidence,
            radius=r,
            label=self.profile.label,
        )
