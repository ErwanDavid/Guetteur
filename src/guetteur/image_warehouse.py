"""Local, content-addressed image storage with per-import provenance."""

from __future__ import annotations

import base64
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile


FAKE_GIF = base64.b64decode(
    "R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="
)


def load_image_config(path: Path) -> dict:
    path = path.resolve()
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("image config must be a JSON object")
    for key in ("database", "image_directory"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError(f"image config requires a nonempty {key}")
        config[key] = (path.parent / config[key]).resolve()
    sources = config.get("sources")
    if not isinstance(sources, list):
        raise ValueError("image config requires a sources list")
    ids = set()
    for source in sources:
        if not isinstance(source, dict) or not isinstance(source.get("id"), str) or not source["id"].strip():
            raise ValueError("each image source requires a nonempty string id")
        if source["id"] in ids:
            raise ValueError(f"duplicate image source id: {source['id']}")
        ids.add(source["id"])
    return config


def connect(config: dict) -> sqlite3.Connection:
    config["database"].parent.mkdir(parents=True, exist_ok=True)
    config["image_directory"].mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(config["database"], timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS images (
            id INTEGER PRIMARY KEY,
            sha256 TEXT NOT NULL UNIQUE,
            relative_path TEXT NOT NULL UNIQUE,
            media_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS image_observations (
            id INTEGER PRIMARY KEY,
            image_id INTEGER NOT NULL REFERENCES images(id),
            source_id TEXT NOT NULL,
            source_snapshot TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            page_url TEXT,
            image_url TEXT,
            metadata TEXT NOT NULL,
            is_fake INTEGER NOT NULL DEFAULT 0 CHECK (is_fake IN (0, 1)),
            imported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        );
        CREATE INDEX IF NOT EXISTS image_observations_image_id ON image_observations(image_id);
    """)
    return db


def image_type(header: bytes) -> tuple[str, str]:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "image/webp", ".webp"
    raise ValueError("unsupported image: expected PNG, JPEG, GIF, or WebP")


def import_image(config: dict, path: Path, source_id: str, *, page_url: str | None = None,
                 image_url: str | None = None, metadata: dict | None = None,
                 is_fake: bool = False) -> tuple[int, bool]:
    source = next((item for item in config["sources"] if item["id"] == source_id), None)
    if source is None:
        raise ValueError(f"unknown image source: {source_id}")
    if source.get("type") == "synthetic" and not is_fake:
        raise ValueError("synthetic sources require --fake")
    if metadata is not None and not isinstance(metadata, dict):
        raise ValueError("metadata must be a JSON object")
    source_json = json.dumps(source, ensure_ascii=False)
    metadata_json = json.dumps(metadata if metadata is not None else {}, ensure_ascii=False)
    directory = config["image_directory"]
    directory.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as src, tempfile.NamedTemporaryFile(dir=directory, delete=False) as dest:
            temporary_path = Path(dest.name)
            header = src.read(12)
            media_type, extension = image_type(header)
            digest.update(header)
            dest.write(header)
            size += len(header)
            while chunk := src.read(1024 * 1024):
                digest.update(chunk)
                dest.write(chunk)
                size += len(chunk)
        sha256 = digest.hexdigest()
        relative_path = sha256 + extension
        target = directory / relative_path
        with closing(connect(config)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id, relative_path FROM images WHERE sha256 = ?", (sha256,)).fetchone()
            if existing:
                image_id = existing["id"]
                target = directory / existing["relative_path"]
                # Restore a missing file from an identical re-import.
                if not target.exists():
                    os.link(temporary_path, target)
                else:
                    with target.open("rb") as stored:
                        if hashlib.file_digest(stored, "sha256").hexdigest() != sha256:
                            raise ValueError(f"stored file does not match its hash: {target}")
            else:
                # An orphaned content-addressed file can remain after an interrupted import.
                if target.exists():
                    with target.open("rb") as stored:
                        if hashlib.file_digest(stored, "sha256").hexdigest() != sha256:
                            raise ValueError(f"stored file does not match its hash: {target}")
                else:
                    os.link(temporary_path, target)
                cursor = db.execute(
                    "INSERT INTO images (sha256, relative_path, media_type, size_bytes) VALUES (?, ?, ?, ?)",
                    (sha256, relative_path, media_type, size),
                )
                image_id = cursor.lastrowid
            db.execute(
                """INSERT INTO image_observations
                   (image_id, source_id, source_snapshot, original_filename, page_url, image_url, metadata, is_fake)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (image_id, source_id, source_json, path.name, page_url, image_url, metadata_json, int(is_fake)),
            )
        return image_id, existing is None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def seed_fake(config: dict) -> tuple[int, bool]:
    """Create one obviously synthetic sample, never a purported sighting."""
    config["image_directory"].mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix="-fake.gif", dir=config["image_directory"], delete=False) as sample:
        sample_path = Path(sample.name)
        sample.write(FAKE_GIF)
    try:
        return import_image(config, sample_path, "synthetic", is_fake=True,
                            metadata={"description": "Synthetic 1x1 placeholder; not a UFO image."})
    finally:
        sample_path.unlink(missing_ok=True)
