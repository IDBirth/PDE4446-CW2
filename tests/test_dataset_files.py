"""Checks on the committed test dataset (data/dataset/<set>/).

These read the real manifests, clips and label files, so they fail if a clip
is edited, re-encoded at the wrong size or cut to a different length, or if a
manifest is edited without refreshing the label files.
"""

import pytest

from pantilt.dataset import OBJECT_LETTERS, SETS, check_clip, load_sets

# Object keys the clips may use: the three tracked objects, or None.
KNOWN_OBJECTS = set(OBJECT_LETTERS.values())


@pytest.fixture(scope="module")
def manifests():
    return load_sets()


def test_every_set_has_a_valid_manifest(manifests):
    assert [m.set_name for m in manifests] == list(SETS)


def test_clip_names_match_their_objects(manifests):
    for manifest in manifests:
        for clip in manifest.clips:
            assert clip.object in KNOWN_OBJECTS, clip.name
            # The letter in the name matches the object (N = no object).
            assert OBJECT_LETTERS[clip.name[0]] == clip.object, clip.name


def test_out_of_lab_set_has_every_object_and_a_no_object_clip(manifests):
    out_of_lab = next(m for m in manifests if m.set_name == "out_of_lab")
    assert {clip.object for clip in out_of_lab.clips} == KNOWN_OBJECTS


def test_committed_clips_and_labels_match_the_manifests(manifests):
    problems = [f"[{m.set_name}] {p}" for m in manifests for clip in m.clips
                for p in check_clip(m, clip)]
    assert problems == []


def test_every_clip_has_a_contact_sheet(manifests):
    missing = [f"{m.set_name}/{clip.name}" for m in manifests for clip in m.clips
               if not m.sheet_path(clip).exists()]
    assert missing == []
