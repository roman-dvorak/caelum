"""`caelum` command line: no arguments runs the service, `caelum config …`
reads and changes the configuration from a shell — no web UI, no login.

Shell access to the camera is the bar, as for resetting a password: the
command works on the same files and Redis the service uses. A change is
validated against the full schema, written to config.json and Redis with a
higher `config_version`, and announced on the change channel — a running
service applies it at once (ConfigManager._listen_for_changes), a stopped one
picks it up at its next start.

Kept apart from `caelum.main` so that `caelum config` does not import the
camera, OpenCV and the rest of the service just to edit a JSON value.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

#: Bootstrap settings of an installed camera (scripts/install-system.sh).
#: Read when the environment does not say where the config lives, so that
#: `sudo caelum config …` works without sourcing it by hand.
SYSTEM_ENV_FILE = Path("/etc/caelum/caelum.env")

#: Same as the import endpoint: never taken from a file.
_NOT_PORTABLE = ("config_version", "redis")


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["config"]:
        sys.exit(config_command(argv[1:]))
    from caelum.main import run

    run()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="caelum config",
        description="Read or change the caelum configuration without the web UI.",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    get = sub.add_parser("get", help="print the configuration, or one value or section of it")
    get.add_argument("path", nargs="?", help="dotted path, e.g. exposure_policy.presets.night")

    set_ = sub.add_parser("set", help="change one or more values")
    set_.add_argument(
        "assignments",
        nargs="+",
        metavar="PATH=VALUE",
        help="VALUE is read as JSON (12, true, [1,2], {...}); anything that is not JSON is a string",
    )
    set_.add_argument("-n", "--dry-run", action="store_true", help="show what would change, change nothing")

    imp = sub.add_parser("import", help="merge a (partial) JSON file, same rules as Settings → Import")
    imp.add_argument("file", type=Path, help="JSON file; '-' reads standard input")
    imp.add_argument("-n", "--dry-run", action="store_true", help="show what would change, change nothing")
    return parser


def config_command(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if "CAELUM_CONFIG_DIR" not in os.environ and SYSTEM_ENV_FILE.is_file():
        from dotenv import load_dotenv

        load_dotenv(SYSTEM_ENV_FILE)
    from caelum.settings import load_settings

    settings = load_settings()

    if args.action == "get":
        current, _, _ = asyncio.run(_load(settings))
        data: Any = current.model_dump(mode="json")
        if args.path:
            try:
                for key in args.path.split("."):
                    data = data[key]
            except (KeyError, TypeError):
                print(f"No such setting: {args.path}", file=sys.stderr)
                return 1
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    if args.action == "set":
        patch: dict[str, Any] = {}
        for assignment in args.assignments:
            path, sep, raw = assignment.partition("=")
            if not sep or not path:
                print(f"Expected PATH=VALUE, got {assignment!r}", file=sys.stderr)
                return 2
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                value = raw
            _put(patch, path.split("."), value)
    else:
        text = sys.stdin.read() if str(args.file) == "-" else args.file.read_text()
        try:
            patch = json.loads(text)
        except json.JSONDecodeError as exc:
            print(f"{args.file}: not valid JSON ({exc})", file=sys.stderr)
            return 1
        if not isinstance(patch, dict):
            print(f"{args.file}: expected a JSON object", file=sys.stderr)
            return 1

    ignored = sorted(key for key in patch if key in _NOT_PORTABLE)
    patch = {key: value for key, value in patch.items() if key not in _NOT_PORTABLE}
    if ignored:
        print(f"Not changed: {', '.join(ignored)} (always kept from this camera)", file=sys.stderr)
    return asyncio.run(_apply(settings, patch, dry_run=args.dry_run))


def _put(target: dict[str, Any], keys: list[str], value: Any) -> None:
    for key in keys[:-1]:
        target = target.setdefault(key, {})
    target[keys[-1]] = value


def _diff(old: Any, new: Any, path: str = "") -> list[tuple[str, Any, Any]]:
    if isinstance(old, dict) and isinstance(new, dict):
        changes = []
        for key in [*old, *(k for k in new if k not in old)]:
            changes += _diff(old.get(key), new.get(key), f"{path}.{key}" if path else str(key))
        return changes
    return [] if old == new else [(path, old, new)]


async def _load(settings):
    """The configuration as the service sees it — the same resolution as
    ConfigManager.start(): disk, unless Redis holds a newer version. Also
    returns the Redis client (None when unreachable) for the write."""
    import redis.asyncio as redis

    from caelum.config import store_disk, store_redis
    from caelum.config.schema import AppConfig

    current = store_disk.read(settings.config_file) or store_disk.read(settings.default_config_file) or AppConfig()
    client: redis.Redis | None = redis.from_url(settings.redis_url, decode_responses=True)
    try:
        await client.ping()
        version = await store_redis.read_version(client, "caelum")
        if version is not None and version > current.config_version:
            current = await store_redis.read(client, "caelum") or current
    except Exception:
        await client.aclose()
        client = None
    return current, client, settings.config_file


async def _apply(settings, patch: dict[str, Any], *, dry_run: bool) -> int:
    from pydantic import ValidationError

    from caelum.config import store_disk, store_redis
    from caelum.config.manager import _deep_merge
    from caelum.config.schema import AppConfig

    current, client, path = await _load(settings)
    try:
        merged = _deep_merge(current.model_dump(mode="json"), patch)
        merged["config_version"] = current.config_version + 1
        try:
            new = AppConfig.model_validate(merged)
        except ValidationError as exc:
            print(f"Refused, nothing changed:\n{exc}", file=sys.stderr)
            return 1

        changes = [
            c for c in _diff(current.model_dump(mode="json"), new.model_dump(mode="json")) if c[0] != "config_version"
        ]
        if not changes:
            print("Matches the current configuration — nothing to change.")
            return 0
        for change_path, old, value in changes:
            print(f"{change_path}: {json.dumps(old, ensure_ascii=False)} -> {json.dumps(value, ensure_ascii=False)}")
        if dry_run:
            print(f"Dry run: {len(changes)} change(s) not applied.")
            return 0

        _write_keeping_owner(path, new, store_disk.write)
        if client is None:
            print(
                f"Written to {path}. Redis is unreachable, so a running caelum does not see it:"
                " restart it (sudo systemctl restart caelum).",
                file=sys.stderr,
            )
            return 0
        await store_redis.write(client, "caelum", new)
        listeners = await store_redis.publish_changed(client, "caelum", new.config_version)
        if listeners:
            print(f"Applied {len(changes)} change(s); the running caelum has taken them over.")
        else:
            print(f"Saved {len(changes)} change(s); caelum is not running and uses them at its next start.")
        if "processing" in {c[0].split(".")[0] for c in changes}:
            print("`processing` is read at startup only: sudo systemctl restart caelum", file=sys.stderr)
        return 0
    finally:
        if client is not None:
            await client.aclose()


def _write_keeping_owner(path: Path, config, write) -> None:
    """store_disk.write replaces the file with a new one, which under sudo
    would belong to root, 0600 — and the service account could no longer
    read its own config. Give the new file the old one's owner and mode."""
    try:
        before = path.stat()
    except FileNotFoundError:
        before = None
    write(path, config)
    if before is not None:
        if os.geteuid() == 0:
            os.chown(path, before.st_uid, before.st_gid)
        os.chmod(path, before.st_mode & 0o7777)
