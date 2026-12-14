"""Cloud storage (Cloudflare R2, S3-compatible).

If R2 keys are not set, uploads are no-ops and ClipForge keeps using the local
filesystem. Set R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY / R2_BUCKET / R2_ENDPOINT
to switch to cloud storage.
"""
from __future__ import annotations

import os


def r2_enabled() -> bool:
    return bool(os.environ.get("R2_ACCESS_KEY_ID") and os.environ.get("R2_BUCKET"))


def _client():
    import boto3

    return boto3.client(
        "s3",
        endpoint_url=os.environ.get("R2_ENDPOINT"),
        aws_access_key_id=os.environ.get("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY"),
        region_name="auto",
    )


def upload_file(path: str, key: str) -> str:
    """Upload a local file to R2. Returns the object key (or the path if disabled)."""
    if not r2_enabled():
        return path
    _client().upload_file(path, os.environ["R2_BUCKET"], key)
    return key


def upload_bytes(data: bytes, key: str, content_type: str) -> str:
    if not r2_enabled():
        return key
    _client().put_object(Bucket=os.environ["R2_BUCKET"], Key=key, Body=data, ContentType=content_type)
    return key


def public_url(key: str) -> str:
    """Build a public URL for an R2 object (requires a public bucket/domain)."""
    endpoint = os.environ.get("R2_ENDPOINT", "")
    bucket = os.environ.get("R2_BUCKET", "")
    # R2 public buckets are usually served from https://pub-<accountid>.r2.dev/<key>
    return f"https://pub-{endpoint.split('//')[1].split('.')[0]}.r2.dev/{key}" if endpoint else key
