"""Checks on the committed test dataset (data/dataset/).

These read the real manifest and clips, so they fail if a clip is edited,
re-encoded at the wrong size or cut to a different length without the
manifest being updated to match.
"""

from pantilt.dataset import MANIFEST_PATH, check_clip, load_manifest

# Object keys the clips may use: the three tracked objects, or None.
KNOWN_OBJECTS = {"ping_pong_ball", "stress_ball", "phone", None}


def test_manifest_is_valid():
    manifest = load_manifest(MANIFEST_PATH)
    assert manifest.clips
    for clip in manifest.clips:
        assert clip.object in KNOWN_OBJECTS, clip.name
        # The letter in the name matches the object (N = no object).
        letter = {"ping_pong_ball": "A", "stress_ball": "B", "phone": "C", None: "N"}
        assert clip.name[0] == letter[clip.object], clip.name


def test_every_object_has_a_clip_and_there_is_a_no_object_clip():
    objects = {clip.object for clip in load_manifest(MANIFEST_PATH).clips}
    assert objects == KNOWN_OBJECTS


def test_committed_clips_match_the_manifest():
    manifest = load_manifest(MANIFEST_PATH)
    problems = [p for clip in manifest.clips for p in check_clip(manifest, clip)]
    assert problems == []


def test_every_clip_has_a_contact_sheet():
    manifest = load_manifest(MANIFEST_PATH)
    missing = [clip.name for clip in manifest.clips if not manifest.sheet_path(clip).exists()]
    assert missing == []
