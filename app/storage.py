"""
Supabase Storage client — used for persisting bin scan images.
"""
from supabase import create_client, Client
from app.config import Config

_client: Client | None = None


def init_storage():
    global _client
    if Config.SUPABASE_URL and Config.SUPABASE_SERVICE_KEY:
        _client = create_client(Config.SUPABASE_URL, Config.SUPABASE_SERVICE_KEY)


def get_storage() -> Client | None:
    return _client


def delete_bin_image(address_id: int, scan_id: int) -> bool:
    """Delete a bin scan image from Supabase Storage. Returns True on success."""
    client = get_storage()
    if not client:
        return False
    try:
        path = f"{address_id}/{scan_id}.jpg"
        client.storage.from_(Config.SUPABASE_BUCKET).remove([path])
        return True
    except Exception:
        return False


def upload_request_image(image_bytes: bytes, request_id: int) -> str | None:
    """
    Upload a special pickup request image to Supabase Storage.
    Returns the public URL, or None if storage is unavailable.
    Path: bin-scans/requests/{request_id}.jpg
    """
    client = get_storage()
    if not client:
        return None
    try:
        path = f"requests/{request_id}.jpg"
        client.storage.from_(Config.SUPABASE_BUCKET).upload(
            path,
            image_bytes,
            {"content-type": "image/jpeg", "upsert": "true"},
        )
        return client.storage.from_(Config.SUPABASE_BUCKET).get_public_url(path)
    except Exception:
        return None


def upload_bin_image(image_bytes: bytes, address_id: int, scan_id: int) -> str | None:
    """
    Upload a bin scan image to Supabase Storage.
    Returns the public URL, or None if storage is unavailable.
    Path: bin-scans/{address_id}/{scan_id}.jpg
    """
    client = get_storage()
    if not client:
        return None
    try:
        path = f"{address_id}/{scan_id}.jpg"
        client.storage.from_(Config.SUPABASE_BUCKET).upload(
            path,
            image_bytes,
            {"content-type": "image/jpeg", "upsert": "true"},
        )
        return client.storage.from_(Config.SUPABASE_BUCKET).get_public_url(path)
    except Exception:
        return None
