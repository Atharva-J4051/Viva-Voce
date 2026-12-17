"""Lightweight synchronous Vercel Blob JSON client using httpx (?cache=0 uncached reads)."""

from __future__ import annotations

import logging
import os
import re
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

_BLOB_API_VERSION = "12"
_BLOB_API_BASE = "https://vercel.com/api/blob"
_BLOB_TIMEOUT_SECONDS = 10.0
_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class VercelBlobJsonClient:
    """Read/write private JSON blobs with `?cache=0` delivery URLs."""

    def __init__(self, prefix: str, *, enabled: bool | None = None) -> None:
        self._prefix = prefix.strip("/")
        if enabled is None:
            self.enabled = bool(self.token())
        else:
            self.enabled = enabled

    @staticmethod
    def token() -> str:
        return (
            os.environ.get("BLOB_READ_WRITE_TOKEN")
            or os.environ.get("VERCEL_BLOB_READ_WRITE_TOKEN")
            or ""
        ).strip()

    @staticmethod
    def store_id(token: str) -> str | None:
        raw_store = os.environ.get("BLOB_STORE_ID", "").strip()
        if raw_store:
            cleaned = raw_store.removeprefix("store_").lower()
            return cleaned or None
        parts = token.split("_")
        # Format: vercel_blob_rw_<STORE_ID>_<SECRET>
        if len(parts) >= 5 and parts[0] == "vercel" and parts[1] == "blob" and parts[2] == "rw":
            return parts[3].lower() or None
        return None

    def pathname(self, item_id: str) -> str | None:
        if not _SAFE_KEY_RE.match(item_id):
            return None
        return f"{self._prefix}/{item_id}.json"

    def uncached_target(self, pathname: str) -> str:
        token = self.token()
        store_id = self.store_id(token)
        if store_id:
            quoted_path = quote(pathname.lstrip("/"), safe="/")
            return f"https://{store_id}.private.blob.vercel-storage.com/{quoted_path}?cache=0"
        return pathname

    def put_json(self, item_id: str, payload: str) -> None:
        if not self.enabled:
            return
        pathname = self.pathname(item_id)
        token = self.token()
        if pathname is None or not token:
            return
        api_base = (
            os.environ.get("VERCEL_BLOB_API_URL")
            or os.environ.get("NEXT_PUBLIC_VERCEL_BLOB_API_URL")
            or _BLOB_API_BASE
        ).rstrip("/")
        try:
            with httpx.Client(timeout=_BLOB_TIMEOUT_SECONDS) as client:
                response = client.put(
                    api_base,
                    params={"pathname": pathname},
                    content=payload.encode("utf-8"),
                    headers={
                        "authorization": f"Bearer {token}",
                        "x-api-version": _BLOB_API_VERSION,
                        "x-vercel-blob-access": "private",
                        "x-add-random-suffix": "0",
                        "x-allow-overwrite": "1",
                        "x-cache-control-max-age": "0",
                        "x-content-type": "application/json",
                    },
                )
                response.raise_for_status()
        except Exception as exc:
            logger.warning("Vercel Blob write skipped (%s)", type(exc).__name__)

    def get_json(self, item_id: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        pathname = self.pathname(item_id)
        token = self.token()
        if pathname is None or not token:
            return None
        target = self.uncached_target(pathname)
        if not target.startswith("https://"):
            return None
        try:
            with httpx.Client(timeout=_BLOB_TIMEOUT_SECONDS) as client:
                response = client.get(
                    target,
                    headers={
                        "authorization": f"Bearer {token}",
                        "x-api-version": _BLOB_API_VERSION,
                    },
                )
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                return response.json()
        except Exception as exc:
            logger.warning("Vercel Blob read failed (%s)", type(exc).__name__)
            return None

    def list_keys(self, limit: int = 25) -> list[str]:
        if not self.enabled:
            return []
        token = self.token()
        if not token:
            return []
        api_base = (
            os.environ.get("VERCEL_BLOB_API_URL")
            or os.environ.get("NEXT_PUBLIC_VERCEL_BLOB_API_URL")
            or _BLOB_API_BASE
        ).rstrip("/")
        prefix = f"{self._prefix}/"
        try:
            with httpx.Client(timeout=_BLOB_TIMEOUT_SECONDS) as client:
                response = client.get(
                    api_base,
                    params={"prefix": prefix, "limit": str(max(1, limit))},
                    headers={
                        "authorization": f"Bearer {token}",
                        "x-api-version": _BLOB_API_VERSION,
                    },
                )
                response.raise_for_status()
                blobs = response.json().get("blobs") or []
                blobs.sort(key=lambda b: str(b.get("uploadedAt") or ""), reverse=True)
                keys: list[str] = []
                for blob in blobs[:limit]:
                    pathname = str(blob.get("pathname") or "")
                    if pathname.startswith(prefix) and pathname.endswith(".json"):
                        item_id = pathname[len(prefix):-5]
                        if _SAFE_KEY_RE.match(item_id):
                            keys.append(item_id)
                return keys
        except Exception as exc:
            logger.warning("Vercel Blob list failed (%s)", type(exc).__name__)
            return []
