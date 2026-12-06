"""Loading and saving the tracker configuration.

The configuration lives in YAML files under config/:

* ``default.yaml`` holds the documented defaults and is edited by hand.
* ``tuned.yaml`` (optional) holds values saved by the tuning tools. It is
  merged on top of the defaults, so tuning never rewrites the commented
  default file.

Typed views of the sections (CameraConfig, ColourProfile) check field names,
so a typo in a YAML key fails loudly instead of being silently ignored.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
DEFAULT_CONFIG = CONFIG_DIR / "default.yaml"
TUNED_CONFIG = CONFIG_DIR / "tuned.yaml"


def deep_merge(base: dict, override: dict) -> dict:
    """Return a copy of ``base`` with ``override`` merged in, recursively."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _read_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping at the top level")
    return data


def load_config(path: str | Path | None = None,
                tuned_path: str | Path | None = TUNED_CONFIG) -> dict:
    """Load the configuration file, then apply tuned overrides if present."""
    config = _read_yaml(Path(path) if path else DEFAULT_CONFIG)
    if tuned_path and Path(tuned_path).exists():
        config = deep_merge(config, _read_yaml(Path(tuned_path)))
    return config


def save_tuned_object(name: str, params: dict,
                      tuned_path: str | Path = TUNED_CONFIG) -> Path:
    """Write one object's tuned parameters to the tuned-overrides file.

    Other objects already in the file are kept.
    """
    tuned_path = Path(tuned_path)
    tuned = _read_yaml(tuned_path) if tuned_path.exists() else {}
    tuned.setdefault("objects", {})[name] = params
    tuned_path.parent.mkdir(parents=True, exist_ok=True)
    with open(tuned_path, "w", encoding="utf-8") as fh:
        fh.write("# Written by the tuning tools. Overrides config/default.yaml.\n")
        yaml.safe_dump(tuned, fh, sort_keys=False, default_flow_style=None)
    return tuned_path


def _from_dict(cls, data: dict[str, Any], section: str):
    """Build a dataclass from a dict, rejecting unknown keys."""
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown key(s) in {section}: {', '.join(sorted(unknown))}")
    return cls(**data)


@dataclass
class CameraConfig:
    """The ``camera`` section."""

    source: int | str = "auto"
    width: int = 640
    height: int = 480
    fps: int = 30
    hfov_deg: float = 45.2
    vfov_deg: float = 34.7

    @classmethod
    def from_dict(cls, data: dict) -> "CameraConfig":
        return _from_dict(cls, data, "camera")


@dataclass
class ColourProfile:
    """Parameters of the colour-blob detector for one object."""

    label: str = ""
    detector: str = "colour"
    hsv_low: tuple[int, int, int] = (0, 0, 0)
    hsv_high: tuple[int, int, int] = (179, 255, 255)
    min_area_px: int = 80
    max_area_frac: float = 0.5
    min_circularity: float = 0.55
    blur_ksize: int = 5
    open_iters: int = 1
    close_iters: int = 2
    # Local leniency (see pantilt/detection/colour.py): next to a blob found
    # with the range above, accept a wider range so the paler, brighter or
    # darker parts of the same object join it.
    local_leniency: bool = False
    local_hue_margin: int = 8        # hue window widened by this much each side
    local_min_sat: int = 40          # saturation floor next to the object
    local_min_val: int = 60          # value floor next to the object
    local_bright_val: int = 200      # over-exposed pixels: at least this bright ...
    local_bright_min_sat: int = 8    # ... with at least a trace of colour, any hue
    local_radius_scale: float = 1.3  # local area: this times the blob's radius
    hold_frames: int = 5             # keep searching near the last position this long

    def __post_init__(self) -> None:
        self.hsv_low = tuple(int(v) for v in self.hsv_low)
        self.hsv_high = tuple(int(v) for v in self.hsv_high)
        if len(self.hsv_low) != 3 or len(self.hsv_high) != 3:
            raise ValueError("hsv_low and hsv_high need three values (H, S, V)")

    @classmethod
    def from_dict(cls, data: dict) -> "ColourProfile":
        return _from_dict(cls, data, "colour profile")

    def to_dict(self) -> dict:
        """Plain dict suitable for YAML (tuples become lists)."""
        out = {f.name: getattr(self, f.name) for f in fields(self)}
        out["hsv_low"] = list(self.hsv_low)
        out["hsv_high"] = list(self.hsv_high)
        return out


@dataclass
class PatternProfile:
    """Parameters of the pattern-ball detector (black patches on a white ball).

    See pantilt/detection/pattern.py for what each stage does.
    """

    label: str = ""
    detector: str = "pattern"
    blur_ksize: int = 3
    # Patches: pixels clearly darker than their surroundings, in compact blobs.
    block_px: int = 41              # window of the local average (odd)
    darker: int = 40                # how much darker than the local average
    min_patch_px: int = 4
    max_patch_px: int = 4000
    min_solidity: float = 0.6       # area / convex hull area: rejects ragged blobs
    max_aspect: float = 3.0         # longest / shortest side: rejects lines (cables)
    # The ring around a patch must be mostly white: colourless, much brighter
    # than the patch, and not dark.
    white_max_s: int = 45
    white_contrast: int = 50
    white_min_v: int = 120
    ring_white_frac: float = 0.6
    # Groups and outline.
    group_scale: float = 3.0        # patches within 3x their combined radii group
    min_group: int = 2              # patches needed to start a detection
    rays: int = 36                  # rays cast to find the rim
    min_rim_step: int = 15          # brightness step that counts as the rim
    min_inliers: float = 0.65       # share of rim points on the fitted circle
    # Memory: after a detection from a group, a single patch near the last
    # position is enough for this many frames.
    hold_frames: int = 8

    @classmethod
    def from_dict(cls, data: dict) -> "PatternProfile":
        return _from_dict(cls, data, "pattern profile")

    def to_dict(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass
class YoloProfile:
    """Parameters of the neural-network detector (YOLO, run by OpenCV's DNN module).

    See pantilt/detection/yolo.py. ``model`` is an ONNX file, relative to the
    repository root unless absolute.
    """

    label: str = ""
    detector: str = "yolo"
    model: str = "models/yolo26s_320.onnx"
    input_size: int = 320            # the size the model was exported at
    classes: tuple[str, ...] = ("cell phone",)    # class names to accept
    # The model's class names in output order; empty means the 80 COCO
    # classes (a model trained only on COCO). A custom-trained model lists
    # its own, e.g. ["Phone"].
    names: tuple[str, ...] = ()
    # Hysteresis: a new object needs ``acquire_conf``. For ``keep_frames``
    # frames after a detection, ``keep_conf`` is enough near the last
    # position (within ``keep_dist`` times the last box's longer side, plus
    # ``keep_margin_px``).
    acquire_conf: float = 0.40
    keep_conf: float = 0.15
    keep_frames: int = 15
    keep_dist: float = 1.0
    keep_margin_px: float = 30.0
    # Colour check: at least ``min_dark_frac`` of the box must be darker
    # than ``dark_v`` (HSV value). The phone's case is black; the white
    # stress ball, which the network sometimes calls a phone, is not.
    # 0 turns the check off.
    dark_v: int = 120
    min_dark_frac: float = 0.30

    def __post_init__(self) -> None:
        self.classes = tuple(self.classes)
        self.names = tuple(self.names)
        if not 0.0 < self.keep_conf <= self.acquire_conf <= 1.0:
            raise ValueError("need 0 < keep_conf <= acquire_conf <= 1")
        if not 0.0 <= self.min_dark_frac <= 1.0:
            raise ValueError("min_dark_frac must be in 0..1")
        if self.input_size % 32:
            raise ValueError("input_size must be a multiple of 32")

    def model_path(self) -> Path:
        path = Path(self.model)
        return path if path.is_absolute() else CONFIG_DIR.parent / path

    @classmethod
    def from_dict(cls, data: dict) -> "YoloProfile":
        return _from_dict(cls, data, "yolo profile")

    def to_dict(self) -> dict:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["classes"] = list(self.classes)        # YAML has no tuples
        data["names"] = list(self.names)
        return data
