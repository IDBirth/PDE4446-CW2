"""Tests for the evaluation tool (pantilt.tools.evaluate)."""

import csv
import io

import numpy as np
import pytest

from pantilt.detection.base import Detection, DetectionResult
from pantilt.tools import evaluate
from pantilt.tools.evaluate import ClipScore, print_table, score_clip, write_csv

FRAME = np.zeros((4, 4, 3), np.uint8)
SEEN = Detection(cx=1, cy=1, bbox=(0, 0, 2, 2), area=4, confidence=1.0)


class ScriptedDetector:
    """Reports a detection on the frames listed in ``hits``."""

    def __init__(self, hits):
        self.hits = list(hits)
        self.frame = 0
        self.resets = 0

    def reset(self):
        self.resets += 1
        self.frame = 0

    def detect(self, frame):
        best = SEEN if self.frame < len(self.hits) and self.hits[self.frame] else None
        self.frame += 1
        return DetectionResult(best=best, elapsed_ms=2.0)


def test_counts_found_and_false_against_the_labels():
    in_view = [False, True, True, True, False]
    hits = [True, True, False, True, False]        # one false, two of three found
    det = ScriptedDetector(hits)
    score = score_clip(det, [FRAME] * 5, in_view, ClipScore("s", "c", own=True))
    assert (score.frames, score.in_view, score.found, score.false) == (5, 3, 2, 1)
    assert score.out_of_view == 2
    assert det.resets == 1                         # memory cleared before the clip


def test_another_objects_clip_counts_every_detection_as_false():
    det = ScriptedDetector([True, False, True])
    score = score_clip(det, [FRAME] * 3, [False] * 3, ClipScore("s", "c", own=False))
    assert (score.found, score.false) == (0, 2)


def test_more_frames_than_labels_is_an_error():
    with pytest.raises(ValueError, match="more frames than labels"):
        score_clip(ScriptedDetector([]), [FRAME] * 3, [True] * 2, ClipScore("s", "c", True))


def test_table_totals_own_and_other_clips_separately():
    own = ClipScore("s", "C_1", True, frames=10, in_view=8, found=6, false=1,
                    times_ms=[1.0] * 10)
    other = ClipScore("s", "A_1", False, frames=20, false=3, times_ms=[3.0] * 20)
    out = io.StringIO()
    print_table([own, other], out)
    text = out.getvalue()
    assert "Found: 6 of 8 frames in view (75%)" in text
    assert "False: 1 in 2 frames of its own clips with it out of view; 3 in 20" in text
    assert "3.0 ms median" in text


def test_csv_has_one_row_per_clip(tmp_path):
    path = tmp_path / "out" / "r.csv"
    write_csv([ClipScore("s", "C_1", True, frames=2, in_view=1, found=1,
                         times_ms=[1.0, 3.0])], path)
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    assert rows == [{"set": "s", "clip": "C_1", "own": "1", "frames": "2", "in_view": "1",
                     "found": "1", "false": "0", "median_ms": "2.00", "p95_ms": "2.90",
                     "checked": "0", "on_object": "0"}]


def test_command_reads_the_dataset_clips_and_labels(monkeypatch, capsys):
    # The real out-of-lab phone clips with a detector that never fires:
    # checks that every clip is read to the end and its labels are used.
    det = ScriptedDetector([])
    monkeypatch.setattr(evaluate, "make_detector", lambda settings: (None, det))
    assert evaluate.main(["--object", "phone", "--set", "out_of_lab", "--own-clips"]) == 0
    text = capsys.readouterr().out
    assert "out_of_lab/C_phone_01" in text and "out_of_lab/A_" not in text
    # C_phone_01-03: 717 + 231 + 206 frames, 677 + 231 + 145 in view.
    assert "Found: 0 of 1053 frames in view (0%)" in text
    assert det.resets == 3


def test_a_variant_profile_is_scored_on_another_objects_clips(monkeypatch, capsys):
    det = ScriptedDetector([])
    monkeypatch.setattr(evaluate, "make_detector", lambda settings: (None, det))
    argv = ["--object", "phone_coco", "--clips-of", "phone", "--set", "out_of_lab", "--own-clips"]
    assert evaluate.main(argv) == 0
    assert "Found: 0 of 1053 frames in view (0%)" in capsys.readouterr().out
