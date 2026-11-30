# apps/profile/storage.py
"""Where profile pictures are kept.

With SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in .env, avatars go to the
public Supabase Storage bucket SUPABASE_AVATAR_BUCKET (default "avatars").
Without them, Django keeps using local media/ (tests and offline dev).

Kodo signs users in with Django, not Supabase Auth, so Storage policies
can't tell Kodo users apart. Instead, the bucket has no write policies at
all: only this server-side code, holding the service key, can upload or
delete. Django decides whose avatar is changed (always request.user).
The key never reaches a template or the browser.

Talks to the Storage REST API with urllib, so no extra dependency.
"""
import logging
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage, Storage
from django.utils.deconstruct import deconstructible

log = logging.getLogger(__name__)

# Some CDNs refuse Python's default "Python-urllib/x.y" user agent.
USER_AGENT = "kodo-django/1.0"


class StorageError(Exception):
    """Supabase Storage refused the request or could not be reached."""


def normalize_supabase_url(url):
    """Reduce whatever was pasted to https://<ref>.supabase.co.

    The dashboard also shows URLs like https://<ref>.supabase.co/rest/v1/
    (the database API). Kept as is, storage calls would go to the database
    API and fail with PGRST125 "Invalid path specified in request URL".
    """
    parts = urllib.parse.urlsplit((url or "").strip().strip('"').strip("'"))
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError(
            f"SUPABASE_URL must look like https://<project-ref>.supabase.co, got {url!r}"
        )
    return f"https://{parts.netloc}"


@deconstructible
class SupabaseStorage(Storage):
    def __init__(self, url=None, key=None, bucket=None, timeout=10):
        self.base_url = normalize_supabase_url(url or settings.SUPABASE_URL)
        self.key = key or settings.SUPABASE_SERVICE_ROLE_KEY
        self.bucket = bucket or settings.SUPABASE_AVATAR_BUCKET
        self.timeout = timeout

    # --- REST helpers -------------------------------------------------------

    def _path(self, name):
        return urllib.parse.quote(name.replace("\\", "/").lstrip("/"))

    def _headers(self, extra=None):
        headers = {"apikey": self.key, "User-Agent": USER_AGENT}
        # Legacy service_role keys are JWTs and also go in Authorization.
        # New "sb_secret_..." keys must only be sent as apikey.
        if self.key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {self.key}"
        headers.update(extra or {})
        return headers

    def _request(self, method, url, data=None, headers=None):
        request = urllib.request.Request(
            url, data=data, method=method, headers=self._headers(headers)
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
        except (urllib.error.URLError, OSError) as exc:
            raise StorageError(f"Could not reach Supabase Storage: {exc}") from exc

    # --- Storage API --------------------------------------------------------

    def _save(self, name, content):
        if hasattr(content, "seek"):
            content.seek(0)
        data = content.read()
        content_type = getattr(content, "content_type", None) or "application/octet-stream"
        status, body = self._request(
            "POST",
            f"{self.base_url}/storage/v1/object/{self.bucket}/{self._path(name)}",
            data=data,
            headers={
                "Content-Type": content_type,
                "x-upsert": "false",       # never overwrite another file
                "cache-control": "max-age=3600",
            },
        )
        if status not in (200, 201):
            raise StorageError(f"Upload refused ({status}): {body[:200]!r}")
        return name

    def delete(self, name):
        if not name:
            return
        status, body = self._request(
            "DELETE",
            f"{self.base_url}/storage/v1/object/{self.bucket}/{self._path(name)}",
        )
        # Storage answers 400 or 404 for a file that is already gone.
        if status not in (200, 204, 400, 404):
            raise StorageError(f"Delete refused ({status}): {body[:200]!r}")

    def exists(self, name):
        # Avatar names contain a random hex part, and uploads use
        # x-upsert: false, so a clash fails loudly instead of overwriting.
        return False

    def url(self, name):
        return f"{self.base_url}/storage/v1/object/public/{self.bucket}/{self._path(name)}"


def describe_key(key):
    """Which kind of Supabase key this is, without revealing it."""
    import base64
    import json

    if not key:
        return "missing", False
    if key.startswith("sb_secret_"):
        return "secret key (sb_secret_...)", True
    if key.startswith("sb_publishable_"):
        return "publishable key (sb_publishable_...): cannot upload, use the secret key", False
    if key.startswith("eyJ") and key.count(".") == 2:
        try:
            payload = key.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            role = json.loads(base64.urlsafe_b64decode(payload)).get("role", "?")
        except ValueError:
            return "JWT that could not be read: copy the key again", False
        if role == "service_role":
            return "legacy service_role key", True
        return f"legacy '{role}' key: cannot upload, use service_role or the secret key", False
    return "unrecognised key: copy it again from Project Settings > API Keys", False


def supabase_configured():
    return bool(
        getattr(settings, "SUPABASE_URL", "")
        and getattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "")
    )


def avatar_storage():
    """Storage for Profile.avatar, picked when Django starts."""
    if supabase_configured():
        try:
            return SupabaseStorage()
        except ValueError as exc:  # stop at startup with a clear message
            raise ImproperlyConfigured(str(exc)) from exc
    return FileSystemStorage()


def delete_quietly(storage, name):
    """Best-effort cleanup of a replaced or removed avatar. A leftover file
    is harmless, so a failure is logged instead of shown to the user."""
    if not name:
        return
    try:
        storage.delete(name)
    except Exception:  # noqa: BLE001 - cleanup must never break the request
        log.warning("Could not delete old avatar %s", name, exc_info=True)
