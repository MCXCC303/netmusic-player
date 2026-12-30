"""Seed an isolated NetMusic-Player demo runtime under .demo/.

Usage:

    .venv/bin/python tools/seed_demo.py

What it does (idempotent: wipes .demo/ and rebuilds from scratch):

1. Reads demo/manifest.json (run tools/prepare_demo.py first if missing).
2. Writes .demo/config/config.toml pointing storage.data_dir at "../data"
   (resolved to .demo/data), server port 1919, public_ip 127.0.0.1.
3. Copies demo/music/ to .demo/library/ (working copy used as the scanned
   source directory, so the source-invalid demo never mutates demo/music/).
4. Uses the real backend service (ConfigStore, Database, Library, Publisher):
   - initializes the admin password (argon2id) for the demo account;
   - scans .demo/library/ (16 tracks);
   - publishes 13 selected tracks in one job (10 stay published, 3 are
     published and then withdrawn);
   - withdraws the 3 configured tracks;
   - mutates the .demo/library/ copy of the source-invalid target and runs
     library.check_sources() so the published entry flips source_invalid;
   - verifies statuses, published/archived files, covers, preview media, and
     public /s/ resolution outcomes.
5. Writes .demo/seed-report.json and prints the launch command.

Environment:
    NETMUSIC_DEMO_PASSWORD   override the demo admin password
                             (default: netmusic-demo-2026 from manifest)
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = REPO_ROOT / "demo"
DEMO_MUSIC_DIR = DEMO_DIR / "music"
MANIFEST_PATH = DEMO_DIR / "manifest.json"

DEMO_RUNTIME_DIR = REPO_ROOT / ".demo"
CONFIG_DIR = DEMO_RUNTIME_DIR / "config"
DATA_DIR = DEMO_RUNTIME_DIR / "data"
LIBRARY_DIR = DEMO_RUNTIME_DIR / "library"
REPORT_PATH = DEMO_RUNTIME_DIR / "seed-report.json"

DEFAULT_PASSWORD = "netmusic-demo-2026"

FALLBACK_PRINT_TEMPLATE = (
    "{title} - {artists}\n"
    "状态：{status}\n"
    "时长：{duration}（{duration_seconds} 秒）\n"
    "链接：{url}\n"
)

LAUNCH_COMMAND = (
    "NETMUSIC_PLAYER_CONFIG_DIR=$PWD/.demo/config .venv/bin/python -m netmusic_player serve"
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fail(message: str) -> None:
    print(f"seed_demo: ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def warn(message: str) -> None:
    print(f"seed_demo: WARNING: {message}", file=sys.stderr)


def guard_runtime_dir() -> None:
    repo = REPO_ROOT.resolve()
    runtime = DEMO_RUNTIME_DIR.resolve()
    if runtime.parent != repo or runtime.name != ".demo":
        fail(f"refusing to touch unexpected runtime dir: {runtime}")
    if CONFIG_DIR.resolve().parent != runtime or DATA_DIR.resolve().parent != runtime:
        fail("runtime subdirectories escaped .demo/")


def load_manifest() -> dict:
    if not MANIFEST_PATH.is_file():
        fail(
            "demo/manifest.json missing; run "
            ".venv/bin/python tools/prepare_demo.py first"
        )
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    tracks = manifest.get("tracks") or []
    if not tracks:
        fail("demo/manifest.json contains no tracks")
    if not DEMO_MUSIC_DIR.is_dir():
        fail("demo/music missing; run .venv/bin/python tools/prepare_demo.py first")
    missing = [t["file"] for t in tracks if not (DEMO_MUSIC_DIR / t["file"]).is_file()]
    if missing:
        fail(f"demo/music is missing files: {missing}; re-run tools/prepare_demo.py")
    return manifest


def build_config_dict() -> dict:
    print_template = FALLBACK_PRINT_TEMPLATE
    try:
        from netmusic_player.config import DEFAULT_TEMPLATE as core_template

        if isinstance(core_template, str) and core_template:
            print_template = core_template
    except Exception:
        pass
    return {
        "storage": {"data_dir": "../data"},
        "server": {
            "listen_host": "127.0.0.1",
            "listen_port": 1919,
            "public_ip": "127.0.0.1",
        },
        "retention": {"days": 30},
        "source_check": {"interval_seconds": 300},
        "transcode": {
            "format": "flac",
            "mp3_bitrate_kbps": 320,
            "flac_sample_rate_hz": 44100,
            "flac_bits_per_sample": 16,
        },
        "print": {"template": print_template},
        "ui": {"language": "zh-CN", "theme": "system"},
    }


def write_config() -> None:
    config = build_config_dict()
    config_file = CONFIG_DIR / "config.toml"
    try:
        import tomli_w

        text = tomli_w.dumps(config)
    except Exception:
        text = _manual_toml(config)
    config_file.write_text(text, encoding="utf-8")


def _toml_str(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _manual_toml(config: dict) -> str:
    lines: list[str] = []
    for section in ("storage", "server", "retention", "source_check", "transcode", "print", "ui"):
        lines.append(f"[{section}]")
        for key, value in config[section].items():
            if isinstance(value, bool):
                rendered = "true" if value else "false"
            elif isinstance(value, int):
                rendered = str(value)
            else:
                rendered = _toml_str(str(value))
            lines.append(f"{key} = {rendered}")
        lines.append("")
    return "\n".join(lines)


def seed_password(db, password: str) -> None:
    from argon2 import PasswordHasher
    from argon2.low_level import Type

    hasher = PasswordHasher(type=Type.ID)
    password_hash = hasher.hash(password)
    now = utc_now_iso()
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE auth SET password_hash = ?, failed_attempts = 0, locked_until = NULL, "
            "updated_at = ? WHERE id = 1",
            (password_hash, now),
        )
        conn.commit()
        row = conn.execute("SELECT id, password_hash FROM auth WHERE id = 1").fetchone()
    if row is None or not row["password_hash"]:
        fail("failed to seed admin password row in auth table")


def pick(record: dict, *keys, default=None):
    for key in keys:
        if key in record:
            return record[key]
    return default


def track_dict(track, cfg) -> dict:
    if hasattr(track, "to_dict"):
        try:
            return track.to_dict(cfg)
        except TypeError:
            pass
    if isinstance(track, dict):
        return track
    if hasattr(track, "__dict__"):
        return dict(track.__dict__)
    fail(f"unsupported track representation: {type(track)!r}")


def wait_for_job(publisher, job_id: str, timeout: float = 240.0) -> dict:
    deadline = time.monotonic() + timeout
    seen_done: set[int] = set()
    job: dict = {}
    while True:
        job = publisher.get_job(job_id)
        items = job.get("items") or []
        for item in items:
            track_id = item.get("track_id")
            if track_id in seen_done:
                continue
            status = item.get("status")
            if status in ("success", "failed", "cancelled"):
                seen_done.add(track_id)
                extra = ""
                if status != "success":
                    extra = f" error={item.get('error_code')}: {item.get('error')}"
                elif item.get("short_hash"):
                    extra = f" hash={item.get('short_hash')}"
                print(
                    f"  publish item track={track_id} status={status}"
                    f"{' (transcode)' if item.get('will_transcode') else ' (copy)'}{extra}"
                )
        if job.get("status") != "running":
            return job
        if time.monotonic() > deadline:
            publisher.cancel_job(job_id)
            fail(f"publish job {job_id} did not finish within {timeout:.0f}s")
        time.sleep(0.08)


def verify_files(library, db, cfg, library_dir: Path) -> None:
    published_dir = Path(cfg.data_dir) / "published"
    archived_dir = Path(cfg.data_dir) / "archived"
    for record in library.list_tracks():
        track = track_dict(record, cfg)
        status = track["status"]
        short_hash = track.get("short_hash")
        ext = track.get("published_ext")
        if status == "published":
            target = published_dir / f"{short_hash}.{ext}"
            if not target.is_file():
                fail(f"published file missing for track {track['id']}: {target}")
            if short_hash and (archived_dir / f"{short_hash}.{ext}").exists():
                fail(f"published track {track['id']} unexpectedly has an archive file")
        elif status == "withdrawn":
            target = archived_dir / f"{short_hash}.{ext}"
            if not target.is_file():
                fail(f"archived file missing for track {track['id']}: {target}")
            if short_hash and (published_dir / f"{short_hash}.{ext}").exists():
                fail(f"withdrawn track {track['id']} unexpectedly has a published file")
        elif status == "unpublished":
            if track.get("short_hash"):
                fail(f"unpublished track {track['id']} has a short_hash")
    covers_dir = Path(cfg.data_dir) / "covers"
    if not covers_dir.is_dir() or not any(covers_dir.iterdir()):
        warn("covers/ directory is empty or missing after scan")


def main() -> int:
    guard_runtime_dir()
    manifest = load_manifest()

    # Make sure backend imports come from the workspace checkout.
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    os.environ["NETMUSIC_PLAYER_CONFIG_DIR"] = str(CONFIG_DIR)

    try:
        from netmusic_player.config import ConfigStore
        from netmusic_player.database import Database
        from netmusic_player.library import Library
        from netmusic_player.logging_setup import configure_logging
    except Exception as exc:
        fail(
            "backend package netmusic_player is not importable yet or is incomplete "
            f"({type(exc).__name__}: {exc}); wait for core/api to land and retry"
        )

    password = os.environ.get("NETMUSIC_DEMO_PASSWORD") or (
        manifest.get("seed_plan", {}).get("demo_password") or DEFAULT_PASSWORD
    )
    if len(password) < 8 or len(password) > 1024:
        fail("demo password must be 8..1024 characters")

    # Wipe and rebuild the isolated runtime.
    if DEMO_RUNTIME_DIR.exists():
        print(f"Wiping existing runtime {DEMO_RUNTIME_DIR.relative_to(REPO_ROOT)}/")
        shutil.rmtree(DEMO_RUNTIME_DIR)
    CONFIG_DIR.mkdir(parents=True, exist_ok=False)
    LIBRARY_DIR.mkdir(parents=True, exist_ok=False)
    write_config()
    shutil.copytree(DEMO_MUSIC_DIR, LIBRARY_DIR, dirs_exist_ok=True)
    print(
        f"Copied {len(manifest['tracks'])} demo tracks to "
        f"{LIBRARY_DIR.relative_to(REPO_ROOT)}/"
    )

    library = None
    db = None
    try:
        store = ConfigStore(CONFIG_DIR)
        cfg = store.get()
        expected_data_dir = DATA_DIR.resolve()
        if Path(cfg.data_dir).resolve() != expected_data_dir:
            fail(
                f"config data_dir resolved to {cfg.data_dir}, expected {expected_data_dir}"
            )
        configure_logging(store.data_dir)
        db = Database(store.db_path)
        db.initialize()
        seed_password(db, password)

        library = Library(store, db)
        library.startup()

        # Scan the copied library folder.
        scan_result = library.scan_folder(str(LIBRARY_DIR))
        scan = scan_result.to_dict(cfg) if hasattr(scan_result, "to_dict") else scan_result
        added = scan.get("added_count")
        expected_total = len(manifest["tracks"])
        print(
            f"Scanned {LIBRARY_DIR.relative_to(REPO_ROOT)}/: "
            f"scanned_files={scan.get('scanned_files')} added={added} "
            f"skipped={scan.get('skipped_count')}"
        )
        if scan.get("skipped"):
            for skipped in scan["skipped"]:
                warn(f"scan skipped {skipped.get('path')}: {skipped.get('reason')} {skipped.get('message', '')}")

        # Map source filename -> track id.
        tracks_by_filename: dict[str, dict] = {}
        for record in library.list_tracks():
            track = track_dict(record, cfg)
            filename = Path(track["source_path"]).name
            tracks_by_filename[filename] = track
        if len(tracks_by_filename) != expected_total:
            fail(
                f"expected {expected_total} tracks after scan, found "
                f"{len(tracks_by_filename)}: {sorted(tracks_by_filename)}"
            )
        manifest_by_file = {t["file"]: t for t in manifest["tracks"]}
        if set(tracks_by_filename) != set(manifest_by_file):
            fail(
                "scanned files do not match manifest: "
                f"extra={sorted(set(tracks_by_filename) - set(manifest_by_file))} "
                f"missing={sorted(set(manifest_by_file) - set(tracks_by_filename))}"
            )

        # Compare parsed metadata against manifest expectations (warn only).
        meta_mismatches: list[str] = []
        for filename, expected in manifest_by_file.items():
            track = tracks_by_filename[filename]
            meta = track.get("metadata") or {}
            for key, want in expected["metadata"].items():
                got = meta.get(key)
                if got != want:
                    meta_mismatches.append(
                        f"{filename}.{key}: got {got!r}, expected {want!r}"
                    )
        if meta_mismatches:
            warn("metadata differs from manifest expectations:")
            for line in meta_mismatches:
                print(f"  - {line}")

        seed_plan = manifest["seed_plan"]
        published_ids_files = [
            # map id -> filename
            next(t["file"] for t in manifest["tracks"] if t["id"] == track_id)
            for track_id in seed_plan["published"]
        ]
        withdrawn_ids_files = [
            next(t["file"] for t in manifest["tracks"] if t["id"] == track_id)
            for track_id in seed_plan["withdrawn"]
        ]
        invalid_files = [
            next(t["file"] for t in manifest["tracks"] if t["id"] == track_id)
            for track_id in seed_plan["source_invalid_after_publish"]
        ]

        publish_files = published_ids_files + withdrawn_ids_files
        publish_ids = [tracks_by_filename[fn]["id"] for fn in publish_files]
        withdrawn_ids = [tracks_by_filename[fn]["id"] for fn in withdrawn_ids_files]

        publisher = library.publisher
        print(f"Publishing {len(publish_ids)} tracks in one job (copy + transcode)...")
        job = publisher.create_job(publish_ids)
        job_id = job["id"]
        print(f"  job {job_id} started")
        job = wait_for_job(publisher, job_id)
        failed_items = [item for item in job.get("items", []) if item.get("status") != "success"]
        if job.get("status") != "completed" or failed_items:
            for item in failed_items:
                print(
                    f"  FAILED track={item.get('track_id')} "
                    f"code={item.get('error_code')} error={item.get('error')}",
                    file=sys.stderr,
                )
            fail(
                f"publish job ended with status={job.get('status')} "
                f"failed={len(failed_items)}"
            )
        print(
            f"  job completed: success={job.get('success_count')} "
            f"failed={job.get('failed_count')} total={job.get('total')}"
        )

        # Withdraw selected tracks.
        for track_id in withdrawn_ids:
            library.withdraw(track_id)
        print(f"Withdrew {len(withdrawn_ids)} tracks")

        # Make one published track source-invalid via its .demo/library copy.
        for filename in invalid_files:
            target_path = LIBRARY_DIR / filename
            marker = b"\n# netmusic-player demo: source bytes modified on this .demo/library copy to trigger source_invalid\n"
            with target_path.open("ab") as handle:
                handle.write(marker)
            print(
                f"Mutated copied source {target_path.relative_to(REPO_ROOT)} "
                "to trigger source_invalid"
            )
        check_result = library.check_sources()
        check = check_result.to_dict(cfg) if hasattr(check_result, "to_dict") else check_result
        invalid_ids_expected = [tracks_by_filename[fn]["id"] for fn in invalid_files]
        invalidated = check.get("invalidated_track_ids") or []
        print(
            f"Source check: checked={check.get('checked')} "
            f"invalidated={invalidated} removed={check.get('removed_track_ids')}"
        )
        for track_id in invalid_ids_expected:
            if track_id not in invalidated:
                fail(
                    f"expected track {track_id} to be invalidated by check_sources(); "
                    f"got invalidated={invalidated}"
                )

        # Final verification.
        final_tracks = [track_dict(t, cfg) for t in library.list_tracks()]
        by_id = {t["id"]: t for t in final_tracks}
        if len(final_tracks) != expected_total:
            fail(f"expected {expected_total} final tracks, found {len(final_tracks)}")
        verify_files(library, db, cfg, LIBRARY_DIR)

        expected_counts = seed_plan["expected_counts_after_seed"]
        actual_counts = {
            "all": len(final_tracks),
            "published": sum(1 for t in final_tracks if t["status"] == "published"),
            "withdrawn": sum(1 for t in final_tracks if t["status"] == "withdrawn"),
            "unpublished": sum(1 for t in final_tracks if t["status"] == "unpublished"),
            "source_invalid": sum(1 for t in final_tracks if t.get("source_invalid")),
        }
        for key, want in expected_counts.items():
            if actual_counts.get(key) != want:
                fail(
                    f"final count mismatch for {key}: got {actual_counts.get(key)}, expected {want}"
                )

        plan_status = {}
        for track_id in seed_plan["published"]:
            plan_status[track_id] = "published"
        for track_id in seed_plan["withdrawn"]:
            plan_status[track_id] = "withdrawn"
        for track_id in seed_plan["unpublished"]:
            plan_status[track_id] = "unpublished"

        report_tracks: list[dict] = []
        for filename, mtrack in manifest_by_file.items():
            track = tracks_by_filename[filename]
            track_id = track["id"]
            final = by_id[track_id]
            desired = plan_status[mtrack["id"]]
            if final["status"] != desired:
                fail(
                    f"track {filename} status {final['status']} != planned {desired}"
                )
            wants_invalid = mtrack["id"] in seed_plan["source_invalid_after_publish"]
            if bool(final.get("source_invalid")) != wants_invalid:
                fail(
                    f"track {filename} source_invalid={final.get('source_invalid')} "
                    f"!= expected {wants_invalid}"
                )
            short_hash = final.get("short_hash")
            if final["status"] in ("published", "withdrawn"):
                if not short_hash or len(short_hash) != 16:
                    fail(f"track {filename} missing 16-char short_hash")
                outcome = library.resolve_public(short_hash)
                outcome_name = outcome.outcome if hasattr(outcome, "outcome") else outcome["outcome"]
                want_outcome = "playable" if final["status"] == "published" else "withdrawn"
                if outcome_name != want_outcome:
                    fail(
                        f"/s/{short_hash} for {filename} resolved to {outcome_name}, "
                        f"expected {want_outcome}"
                    )
            else:
                if short_hash:
                    fail(f"unpublished track {filename} unexpectedly has short_hash")
            if final["status"] == "published" and final.get("preview_available") is False:
                warn(f"track {filename} reports preview_available=False")
            report_tracks.append(
                {
                    "track_id": track_id,
                    "id": mtrack["id"],
                    "file": filename,
                    "title": (final.get("metadata") or {}).get("title", ""),
                    "artists": (final.get("metadata") or {}).get("artists", []),
                    "status": final["status"],
                    "source_invalid": bool(final.get("source_invalid")),
                    "short_hash": short_hash,
                    "published_ext": final.get("published_ext"),
                    "publish_mode": final.get("publish_mode"),
                    "duration_seconds": final.get("duration_seconds"),
                    "has_cover": bool(final.get("has_cover")),
                    "cover_url": final.get("cover_url"),
                    "preview_available": final.get("preview_available"),
                    "public_url": final.get("public_url"),
                    "source_path": final.get("source_path"),
                }
            )

        # Verify source-invalid published track preview still points at published file.
        for filename in invalid_files:
            track_id = tracks_by_filename[filename]["id"]
            preview = library.get_preview_media(track_id)
            preview_path = Path(getattr(preview, "path", None) or preview["path"])
            published_dir = (Path(cfg.data_dir) / "published").resolve()
            if preview_path.resolve().parent != published_dir:
                fail(
                    f"source-invalid published track {filename} preview resolved to "
                    f"{preview_path}, expected a file under {published_dir}"
                )
            # Source copy must still differ from the recorded source hash.
            check_again = library.check_sources()
            check_again_dict = (
                check_again.to_dict(cfg) if hasattr(check_again, "to_dict") else check_again
            )
            if tracks_by_filename[filename]["id"] in (
                check_again_dict.get("recovered_track_ids") or []
            ):
                fail(f"source-invalid track {filename} unexpectedly recovered")

        report = {
            "seeded_at": utc_now_iso(),
            "runtime_dir": ".demo",
            "config_dir": ".demo/config",
            "config_file": ".demo/config/config.toml",
            "data_dir": ".demo/data",
            "db_path": ".demo/data/data.sqlite3",
            "library_dir": ".demo/library",
            "launch_command": LAUNCH_COMMAND,
            "admin_url": "http://127.0.0.1:1919/admin/",
            "password": {
                "default": password == DEFAULT_PASSWORD,
                "source": "default (documented in demo/README.md)"
                if password == DEFAULT_PASSWORD
                else "NETMUSIC_DEMO_PASSWORD environment override",
            },
            "counts": actual_counts,
            "tracks": report_tracks,
            "checks": {
                "scan_added": added,
                "scan_skipped": scan.get("skipped_count"),
                "publish_job_id": job_id,
                "publish_success": job.get("success_count"),
                "publish_failed": job.get("failed_count"),
                "withdrawn": len(withdrawn_ids),
                "source_invalid_track_ids": invalidated,
                "metadata_mismatch_count": len(meta_mismatches),
            },
        }
        REPORT_PATH.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        print("")
        print(
            "Demo seeded: "
            f"{actual_counts['published']} published "
            f"({actual_counts['source_invalid']} source-invalid), "
            f"{actual_counts['withdrawn']} withdrawn, "
            f"{actual_counts['unpublished']} unpublished"
        )
        if password == DEFAULT_PASSWORD:
            print(f"Admin password: {password}")
        else:
            print("Admin password: from NETMUSIC_DEMO_PASSWORD")
        print(f"Report: {REPORT_PATH.relative_to(REPO_ROOT)}")
        print("")
        print("Launch the demo server with:")
        print(f"  {LAUNCH_COMMAND}")
        print("Then open http://127.0.0.1:1919/admin/")
        return 0
    finally:
        if library is not None:
            try:
                library.shutdown()
            except Exception as exc:
                warn(f"library.shutdown failed: {exc}")
        if db is not None:
            try:
                db.close()
            except Exception as exc:
                warn(f"db.close failed: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
