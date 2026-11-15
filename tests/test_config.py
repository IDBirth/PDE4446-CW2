"""Tests for configuration loading, merging and saving."""

import pytest

from pantilt.config import (
    CameraConfig,
    ColourProfile,
    deep_merge,
    load_config,
    save_tuned_object,
)


def test_default_config_has_camera_and_ball_profiles():
    config = load_config(tuned_path=None)
    camera = CameraConfig.from_dict(config["camera"])
    assert (camera.width, camera.height) == (640, 480)
    assert list(config["objects"])[0] == "ping_pong_ball"     # Object A is the default
    for name in ("ping_pong_ball", "tennis_ball"):
        profile = ColourProfile.from_dict(config["objects"][name])
        assert profile.detector == "colour"
        assert profile.hsv_low[0] < profile.hsv_high[0]


def test_unknown_keys_are_rejected():
    with pytest.raises(ValueError, match="hsv_lwo"):
        ColourProfile.from_dict({"hsv_lwo": [0, 0, 0]})
    with pytest.raises(ValueError, match="widht"):
        CameraConfig.from_dict({"widht": 640})


def test_deep_merge_overrides_nested_values_only():
    base = {"a": {"x": 1, "y": 2}, "b": 3}
    merged = deep_merge(base, {"a": {"y": 20}})
    assert merged == {"a": {"x": 1, "y": 20}, "b": 3}
    assert base["a"]["y"] == 2                         # input untouched


def test_tuned_values_override_defaults(tmp_path):
    tuned = tmp_path / "tuned.yaml"
    profile = ColourProfile.from_dict(load_config(tuned_path=None)["objects"]["ping_pong_ball"])
    profile.hsv_low = (8, 170, 120)
    save_tuned_object("ping_pong_ball", profile.to_dict(), tuned)

    config = load_config(tuned_path=tuned)
    assert config["objects"]["ping_pong_ball"]["hsv_low"] == [8, 170, 120]
    assert config["camera"]["width"] == 640            # untouched sections survive


def test_saving_one_object_keeps_others(tmp_path):
    tuned = tmp_path / "tuned.yaml"
    save_tuned_object("a", {"min_area_px": 1}, tuned)
    save_tuned_object("b", {"min_area_px": 2}, tuned)
    config = load_config(tuned_path=tuned)
    assert config["objects"]["a"]["min_area_px"] == 1
    assert config["objects"]["b"]["min_area_px"] == 2
