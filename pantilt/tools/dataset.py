"""Build, check and list the test dataset described by data/dataset/manifest.yaml.

    python -m pantilt.tools.dataset list           # what is in the dataset
    python -m pantilt.tools.dataset check          # do the clips match the manifest?
    python -m pantilt.tools.dataset build          # cut clips + contact sheets
    python -m pantilt.tools.dataset build --clip A_ping_pong_ball_01
    python -m pantilt.tools.dataset sheets         # redraw contact sheets only

``build`` needs the original recordings in data/recordings/ (they are not in
git) and checks each one against the SHA-256 in the manifest before cutting,
so a clip can only be rebuilt from the exact file it was first cut from.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2

from pantilt.dataset import (
    MANIFEST_PATH,
    REPO_ROOT,
    Clip,
    DatasetError,
    Manifest,
    check_clip,
    contact_sheet,
    cut_clip,
    load_manifest,
    sha256_file,
    video_info,
)


def shown(path: Path) -> str:
    """A path relative to the repository when it is inside it, for printing."""
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def select_clips(manifest: Manifest, names: list[str] | None) -> list[Clip]:
    if not names:
        return list(manifest.clips)
    return [manifest.clip(name) for name in names]


def cmd_list(manifest: Manifest, args: argparse.Namespace) -> int:
    print(f"{'clip':24s} {'object':16s} {'length':>7s} {'object in view':>16s}  built")
    for clip in select_clips(manifest, args.clip):
        fps = manifest.source_of(clip).fps
        view = ", ".join(f"{(first - clip.start) / fps:.1f}-{(end - clip.start) / fps:.1f}s"
                         for first, end in clip.object_frames) or "-"
        built = "yes" if manifest.clip_path(clip).exists() else "no"
        print(f"{clip.name:24s} {clip.object or '(none)':16s} "
              f"{clip.n_frames / fps:6.1f}s {view:>16s}  {built}")
        if args.verbose:
            print(f"    {clip.description}")
            for ev in clip.events:
                t0 = (ev.start - clip.start) / fps
                t1 = (ev.end - clip.start) / fps
                print(f"    {t0:5.1f}-{t1:5.1f} s  {ev.note}")
    return 0


def cmd_check(manifest: Manifest, args: argparse.Namespace) -> int:
    problems = []
    for clip in select_clips(manifest, args.clip):
        found = check_clip(manifest, clip)
        problems += found
        print(f"{clip.name:24s} {'OK' if not found else 'PROBLEM'}")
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


def cmd_build(manifest: Manifest, args: argparse.Namespace) -> int:
    clips = select_clips(manifest, args.clip)
    if args.source and len({clip.source for clip in clips}) > 1:
        raise DatasetError("--source can only be used when all selected clips "
                           "come from one recording")
    sources = verify_sources(manifest, clips, args.source, args.no_verify)
    failed = 0
    for clip in clips:
        out = manifest.clip_path(clip)
        used = cut_clip(sources[clip.source], out, clip.start, clip.end,
                        manifest.width, manifest.crf, encoder=args.encoder)
        problems = check_clip(manifest, clip)
        sheet = write_sheet(manifest, clip, args.step)
        size_kb = out.stat().st_size / 1024
        print(f"{clip.name:24s} {clip.n_frames:5d} frames  {size_kb:7.0f} KB  ({used})  "
              f"sheet: {shown(sheet)}")
        for problem in problems:
            print("  PROBLEM: " + problem)
        failed += bool(problems)
    return 1 if failed else 0


def cmd_sheets(manifest: Manifest, args: argparse.Namespace) -> int:
    for clip in select_clips(manifest, args.clip):
        path = write_sheet(manifest, clip, args.step)
        print(f"{clip.name:24s} {shown(path)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH,
                        help="manifest file (default: data/dataset/manifest.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="list the clips")
    p_list.add_argument("-v", "--verbose", action="store_true",
                        help="also show descriptions and events")
    p_check = sub.add_parser("check", help="check built clips against the manifest")
    p_build = sub.add_parser("build", help="cut clips from the source recordings")
    p_build.add_argument("--source", type=Path,
                         help="path to the source recording, if not in data/recordings/")
    p_build.add_argument("--encoder", choices=["auto", "ffmpeg", "opencv"], default="auto",
                         help="ffmpeg gives H.264 (smaller); opencv needs no extra install")
    p_build.add_argument("--no-verify", action="store_true",
                         help="skip the SHA-256 check of the source recording")
    p_sheets = sub.add_parser("sheets", help="redraw the contact sheets")
    for p in (p_list, p_check, p_build, p_sheets):
        p.add_argument("--clip", action="append", help="only this clip (repeatable)")
    for p in (p_build, p_sheets):
        p.add_argument("--step", type=float, default=0.5,
                       help="seconds between contact-sheet thumbnails (default 0.5)")

    args = parser.parse_args(argv)
    commands = {"list": cmd_list, "check": cmd_check, "build": cmd_build,
                "sheets": cmd_sheets}
    try:
        manifest = load_manifest(args.manifest)
        return commands[args.command](manifest, args)
    except DatasetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
