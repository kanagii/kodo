# apps/profile/avatars.py
"""Profile picture checks and paths.

The file's real format is read with Pillow (already needed by ImageField),
so a renamed .exe or an SVG with script inside is rejected no matter what
its name or the browser's content type says.
"""
import os
import uuid

from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

MAX_AVATAR_BYTES = 2 * 1024 * 1024          # 2 MB, same as the bucket limit
MAX_AVATAR_PIXELS = 4096 * 4096             # stops decompression bombs

# Pillow format -> (file extension, content type)
ALLOWED_FORMATS = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
    "GIF": ("gif", "image/gif"),
}
ALLOWED_LABEL = "JPG / JPEG / JFIF, PNG, WebP or GIF"


def inspect_image(file):
    """Return (extension, content type) of a supported image, or raise
    ValidationError with a message that can be shown to the user."""
    try:
        file.seek(0)
        with Image.open(file) as image:
            fmt = image.format
            width, height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ValidationError(f"That file isn't a readable image. Use {ALLOWED_LABEL}.")
    finally:
        file.seek(0)

    if fmt not in ALLOWED_FORMATS:
        raise ValidationError(f"{fmt or 'That'} images aren't supported. Use {ALLOWED_LABEL}.")
    if width * height > MAX_AVATAR_PIXELS:
        raise ValidationError("That image is too large. Keep it under 4096 × 4096 pixels.")
    return ALLOWED_FORMATS[fmt]


def validate_avatar(file):
    """Check an uploaded avatar. On success, renames the upload to the
    extension of its real format and sets the matching content type."""
    if file is None:
        raise ValidationError("Choose an image first.")
    if file.size > MAX_AVATAR_BYTES:
        raise ValidationError("Avatar must be 2 MB or smaller.")
    ext, content_type = inspect_image(file)
    file.name = f"avatar.{ext}"
    file.content_type = content_type
    return file


def avatar_upload_path(instance, filename):
    """avatars/<user id>/<random>.<ext>: each user's files sit in their own
    folder, and a new upload never reuses an old URL (no stale caches)."""
    ext = os.path.splitext(filename)[1].lower() or ".jpg"
    return f"avatars/{instance.user_id}/{uuid.uuid4().hex}{ext}"
