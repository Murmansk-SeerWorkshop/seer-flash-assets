"""Build Flash PNGs with the SeerAPI renderer, independently of game publication."""

import argparse
import json
import logging
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

from effect_icon_build_types import EffectIconAssetCheck, EffectIconBuildConfig
from effect_icon_png_renderer import _render_effect_icon_png, visible_png_pixel_count


def digest(data):
    return sha256(data).hexdigest()


def settings(cache):
    return EffectIconBuildConfig(
        unity_asset_prefix="",
        unity_asset_suffix="",
        unity_png_enabled=False,
        default_package_base_url="",
        default_package_name="",
        effect_icon_asset_base_url="https://seer.61.com/resource/effectIcon/",
        effect_icon_asset_suffix=".swf",
        asset_verify_timeout_seconds=20,
        asset_verify_workers=4,
        prefer_flash=True,
        png_render_enabled=True,
        png_require_cached=False,
        java_command="java",
        ffdec_jar=Path("/opt/ffdec/ffdec.jar"),
        render_zoom=6,
        render_timeout_seconds=60,
        composite_render_timeout_seconds=45,
        shape_render_timeout_seconds=30,
        render_workers=2,
        cache_version="flash",
        cache_dir=cache,
        max_png_dimension=1024,
    )


def entry(key, data, swf_hash, config):
    if not visible_png_pixel_count(data, config=config):
        raise ValueError("transparent PNG")
    path = Path(f"effectIcon/{key}.png")
    path.write_bytes(data)
    return {"path": path.as_posix(), "sha256": digest(data), "swf_sha256": swf_hash}


def refresh(key, previous, config):
    url = f"{config.effect_icon_asset_base_url}{key}.swf"
    with urlopen(url, timeout=20) as response:
        data = response.read(8388609)
    if len(data) > 8388608 or data[:3] not in (b"FWS", b"CWS", b"ZWS"):
        raise ValueError("unexpected SWF payload")
    fingerprint = digest(data)
    if previous and previous["swf_sha256"] == fingerprint:
        return previous
    check = EffectIconAssetCheck(
        key, url, True, 200, "application/x-shockwave-flash", len(data), ""
    )
    result = _render_effect_icon_png(
        key,
        check,
        config=config,
        download_effect_icon=lambda _: data,
        logger=logging.getLogger("flash"),
    )
    if not result.available:
        raise ValueError(result.error)
    return entry(key, result.data, fingerprint, config)


def build(db, seed, config, shard, total):
    manifest = Path("manifest.json")
    old = json.loads(manifest.read_bytes())["icons"] if manifest.exists() else {}
    if seed and old:
        raise ValueError("bootstrap only on an empty repository")
    keys = {
        row[0]
        for row in db.execute(
            "SELECT DISTINCT icon_id FROM soulmark_icon WHERE icon_id > 0"
        )
    }
    if not keys:
        raise ValueError("empty input")
    Path("effectIcon").mkdir(exist_ok=True)
    icons = {}
    errors = {}
    for key in sorted(keys):
        previous = old.get(str(key))
        path = Path(f"effectIcon/{key}.png")
        if (
            previous
            and previous["path"] == path.as_posix()
            and path.exists()
            and digest(path.read_bytes()) == previous["sha256"]
        ):
            icons[str(key)] = previous
    if seed:
        for key, png in db.execute(
            "SELECT DISTINCT icon_id, flash_icon_png FROM soulmark_icon WHERE flash_icon_png IS NOT NULL AND icon_id > 0"
        ):
            if str(key) in icons:
                raise ValueError(f"conflicting PNGs for {key}")
            icons[str(key)] = entry(key, png, None, config)
    else:
        from urllib.error import HTTPError

        with ThreadPoolExecutor(max_workers=config.render_workers) as pool:
            jobs = {
                key: pool.submit(refresh, key, icons.get(str(key)), config)
                for key in sorted(keys)
                if key % total == shard or str(key) not in icons
            }
            for key, job in jobs.items():
                try:
                    icons[str(key)] = job.result()
                except (OSError, ValueError) as exc:
                    errors[str(key)] = str(exc)[:300]
                    if isinstance(exc, ValueError) or (
                        isinstance(exc, HTTPError) and exc.code in (404, 410)
                    ):
                        icons.pop(str(key), None)
    if not icons:
        raise ValueError("no successful conversions")
    report = {
        "total": len(keys),
        "published": len(icons),
        "missing": sorted(keys - set(map(int, icons))),
        "errors": errors,
    }
    print(json.dumps(report)[:1000])
    Path("report.json").write_text(json.dumps(report, indent=2))
    manifest.write_text(json.dumps({"icons": icons}, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--total", type=int, default=1)
    args = parser.parse_args()
    if not 0 <= args.shard < args.total:
        parser.error("invalid shard")
    with (
        tempfile.TemporaryDirectory() as tmp,
        sqlite3.connect(
            args.database.resolve().as_uri() + "?mode=ro", uri=True
        ) as conn,
    ):
        build(conn, args.seed, settings(Path(tmp)), args.shard, args.total)
