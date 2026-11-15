"""Build, check and list the test dataset (data/dataset/<set>/manifest.yaml).

    python -m pantilt.tools.dataset list -v        # what is in each set
    python -m pantilt.tools.dataset check          # do clips and labels match?
    python -m pantilt.tools.dataset build          # cut clips, labels, sheets
    python -m pantilt.tools.dataset build --set in_lab --clip A_ping_pong_ball_01
    python -m pantilt.tools.dataset refresh        # rewrite labels and sheets
                                                   # after editing a manifest

Every command works on all sets (in_lab and out_of_lab) unless --set is given.

``build`` needs the original recordings in data/recordings/<set>/
(committed alongside the clips) and checks each one against the SHA-256 in
the manifest before cutting, so a clip can only be rebuilt from the exact
file it was first cut from. ``refresh`` needs only the committed clips.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2

from pantilt.dataset import (
    REPO_ROOT,
    SETS,
    Clip,
    DatasetError,
    Manifest,
    check_clip,
    contact_sheet,
    cut_clip,
    load_manifest,
    load_sets,
    sha256_file,
    video_info,
    write_labels,
)


def shown(path: Path) -> str:
    """A path relative to the repository when it is inside it, for printing."""
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def select_clips(manifest: Manifest, names: list[str] | None) -> list[Clip]:
    """The clips of ``manifest`` named in ``names`` (all of them if None)."""
    if not names:
        return list(manifest.clips)
    return [clip for clip in manifest.clips if clip.name in names]


def cmd_list(manifest: Manifest, args: argparse.Namespace) -> int:
    clips = select_clips(manifest, args.clip)
    print(f"[{manifest.set_name}] {len(clips)} clip(s)")
    if not clips:
        return 0
    print(f"  {'clip':24s} {'object':16s} {'length':>7s} {'object in view':>16s}  built")
    for clip in clips:
        fps = manifest.source_of(clip).fps
        view = ", ".join(f"{(first - clip.start) / fps:.1f}-{(end - clip.start) / fps:.1f}s"
                         for first, end in clip.object_frames) or "-"
        built = "yes" if manifest.clip_path(clip).exists() else "no"
        print(f"  {clip.name:24s} {clip.object or '(none)':16s} "
              f"{clip.n_frames / fps:6.1f}s {view:>16s}  {built}")
        if args.verbose:
            print(f"      {clip.description}")
            for ev in clip.events:
                t0 = (ev.start - clip.start) / fps
                t1 = (ev.end - clip.start) / fps
                print(f"      {t0:5.1f}-{t1:5.1f} s  {ev.note}")
    return 0


def cmd_check(manifest: Manifest, args: argparse.Namespace) -> int:
    problems = []
    for clip in select_clips(manifest, args.clip):
        found = check_clip(manifest, clip)
        problems += found
        print(f"[{manifest.set_name}] {clip.name:24s} {'OK' if not found else 'PROBLEM'}")
    for problem in problems:
        print("  " + problem)
    return 1 if problems else 0


def verify_sources(manifest: Manifest, clips: list[Clip], source_override: Path | None,
                   skip_hash: bool) -> dict[str, Path]:
    """Find each needed source recording and check it is the expected file."""
    paths: dict[str, Path] = {}
    for name in sorted({clip.source for clip in clips}):
        src = manifest.sources[name]
        path = source_override or src.path(REPO_ROOT)
        if not path.exists():
            raise DatasetError(f"source {name!r} not found at {path}; copy the original "
                               f"recording there or pass --source")
        if not skip_hash:
            print(f"checking {path.name} ...", end=" ", flush=True)
            digest = sha256_file(path)
            if digest != src.sha256:
                raise DatasetError(f"{path} does not match the manifest "
                                   f"(sha256 {digest[:12]}..., expected {src.sha256[:12]}...); "
                                   f"pass --no-verify to cut it anyway")
            print("sha256 OK")
        info = video_info(path)
        if (info.width, info.height) != (src.width, src.height):
            raise DatasetError(f"{path} is {info.width}x{info.height}, "
                               f"manifest says {src.width}x{src.height}")
        paths[name] = path
    return paths


def write_sheet(manifest: Manifest, clip: Clip, step_s: float) -> Path:
    fps = manifest.source_of(clip).fps
    sheet = contact_sheet(manifest.clip_path(clip), clip, fps, step_s=step_s)
    path = manifest.sheet_path(clip)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), sheet, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return path


def build_clips(manifest: Manifest, clips: list[Clip], source_override: Path | None = None,
                skip_hash: bool = False, encoder: str = "auto", step_s: float = 0.5) -> int:
    """Cut each clip, write its label file and contact sheet, then check it.

    Returns the number of clips with problems (0 if all are fine).
    """
    if source_override and len({clip.source for clip in clips}) > 1:
        raise DatasetError("--source can only be used when all selected clips "
                           "come from one recording")
    sources = verify_sources(manifest, clips, source_override, skip_hash)
    failed = 0
    for clip in clips:
        out = manifest.clip_path(clip)
        used = cut_clip(sources[clip.source], out, clip.start, clip.end,
                        manifest.width, manifest.crf, encoder=encoder)
        write_labels(manifest, clip)
        sheet = write_sheet(manifest, clip, step_s)
        problems = check_clip(manifest, clip)
        size_kb = out.stat().st_size / 1024
        print(f"[{manifest.set_name}] {clip.name:24s} {clip.n_frames:5d} frames  "
              f"{size_kb:7.0f} KB  ({used})  sheet: {shown(sheet)}")
        for problem in problems:
            print("  PROBLEM: " + problem)
        failed += bool(problems)
    return failed


def cmd_build(manifest: Manifest, args: argparse.Namespace) -> int:
    clips = select_clips(manifest, args.clip)
    if not clips:
        return 0
    return 1 if build_clips(manifest, clips, args.source, args.no_verify,
                            args.encoder, args.step) else 0


def cmd_refresh(manifest: Manifest, args: argparse.Namespace) -> int:
    for clip in select_clips(manifest, args.clip):
        labels = write_labels(manifest, clip)
        sheet = write_sheet(manifest, clip, args.step)
        print(f"[{manifest.set_name}] {clip.name:24s} {shown(labels)}  {shown(sheet)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    # Options every command takes, accepted after the command name.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--set", dest="sets", action="append", choices=SETS,
                        help="only this set (repeatable; default: all sets)")
    common.add_argument("--manifest", type=Path,
                        help="use this manifest file instead of the sets")
    common.add_argument("--clip", action="append", help="only this clip (repeatable)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", parents=[common], help="list the clips")
    p_list.add_argument("-v", "--verbose", action="store_true",
                        help="also show descriptions and events")
    sub.add_parser("check", parents=[common],
                   help="check built clips and labels against the manifest")
    p_build = sub.add_parser("build", parents=[common],
                             help="cut clips from the source recordings")
    p_build.add_argument("--source", type=Path,
                         help="path to the source recording, if not in data/recordings/")
    p_build.add_argument("--encoder", choices=["auto", "ffmpeg", "opencv"], default="auto",
                         help="ffmpeg gives H.264 (smaller); opencv needs no extra install")
    p_build.add_argument("--no-verify", action="store_true",
                         help="skip the SHA-256 check of the source recording")
    p_refresh = sub.add_parser("refresh", parents=[common],
                               help="rewrite label files and contact sheets from the manifest")
    for p in (p_build, p_refresh):
        p.add_argument("--step", type=float, default=0.5,
                       help="seconds between contact-sheet thumbnails (default 0.5)")

    args = parser.parse_args(argv)
    commands = {"list": cmd_list, "check": cmd_check, "build": cmd_build,
                "refresh": cmd_refresh}
    try:
        manifests = [load_manifest(args.manifest)] if args.manifest else load_sets(args.sets)
        if args.clip:
            known = {clip.name for m in manifests for clip in m.clips}
            missing = sorted(set(args.clip) - known)
            if missing:
                raise DatasetError(f"no clip named {', '.join(missing)}")
        codes = [commands[args.command](manifest, args) for manifest in manifests]
        return max(codes, default=0)
    except DatasetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
