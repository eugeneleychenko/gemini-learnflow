"""
Image storage for Mythweaver.

Takes raw image bytes from an InterleavedBlock and:
  1. Writes them to disk under IMAGE_DIR.
  2. Returns the public URL path (served via FastAPI StaticFiles or GCS).

For local/dev: saves to ./images/<session>/<uuid>.png
For production: uploads to Google Cloud Storage.

Env vars:
  IMAGE_DIR       — local directory for images (default: ./images)
  GCS_BUCKET      — if set, upload to this GCS bucket instead of disk
  IMAGE_BASE_URL  — base URL prefix for image URLs (default: /images)
"""
from __future__ import annotations

import logging
import mimetypes
import os
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

# Defaults — overridden by environment variables
_IMAGE_DIR = Path(os.environ.get("IMAGE_DIR", "/tmp/learnflow-images"))
_IMAGE_BASE_URL = os.environ.get("IMAGE_BASE_URL", "/images")
_GCS_BUCKET = os.environ.get("GCS_BUCKET", "")


def _ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# GCS upload (optional)
# ---------------------------------------------------------------------------

def _upload_to_gcs(data: bytes, blob_name: str, mime_type: str) -> str:
    """Upload image bytes to GCS; returns the public URL."""
    from google.cloud import storage  # type: ignore

    client = storage.Client()
    bucket = client.bucket(_GCS_BUCKET)
    blob = bucket.blob(blob_name)
    blob.upload_from_string(data, content_type=mime_type)
    # Make publicly readable (adjust ACL for production)
    blob.make_public()
    return blob.public_url


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class StoredImage:
    """Result of saving one image."""

    def __init__(self, *, filename: str, local_path: Path, url: str, mime_type: str):
        self.filename = filename
        self.local_path = local_path
        self.url = url
        self.mime_type = mime_type

    def __repr__(self) -> str:
        return f"<StoredImage {self.filename} -> {self.url}>"


def save_image(
    image_bytes: bytes,
    *,
    session_id: str,
    mime_type: str = "image/png",
    alt_text: str = "",
) -> StoredImage:
    """
    Persist image bytes and return a StoredImage with URL for the frontend.

    If GCS_BUCKET is set, uploads to GCS.
    Otherwise, writes to IMAGE_DIR/<session_id>/<uuid>.<ext>.
    """
    ext = _ext_for_mime(mime_type)
    filename = f"{uuid.uuid4().hex}{ext}"
    blob_name = f"{session_id}/{filename}"

    if _GCS_BUCKET:
        url = _upload_to_gcs(image_bytes, blob_name, mime_type)
        local_path = _IMAGE_DIR / blob_name  # still save locally as cache
        _ensure_dir(local_path.parent)
        local_path.write_bytes(image_bytes)
        logger.info("Uploaded image to GCS: %s → %s", blob_name, url)
    else:
        local_path = _IMAGE_DIR / session_id / filename
        _ensure_dir(local_path.parent)
        local_path.write_bytes(image_bytes)
        url = f"{_IMAGE_BASE_URL}/{session_id}/{filename}"
        logger.info("Saved image locally: %s → %s", local_path, url)

    return StoredImage(
        filename=filename,
        local_path=local_path,
        url=url,
        mime_type=mime_type,
    )


def get_image_dir() -> Path:
    """Return the root image storage directory (used to mount StaticFiles)."""
    _ensure_dir(_IMAGE_DIR)
    return _IMAGE_DIR


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ext_for_mime(mime_type: str) -> str:
    """Map mime type → file extension."""
    mapping = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }
    return mapping.get(mime_type) or (mimetypes.guess_extension(mime_type) or ".png")
