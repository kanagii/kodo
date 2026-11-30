# apps/profile/management/commands/check_avatar_storage.py
"""Find out why profile picture uploads fail.

    python manage.py check_avatar_storage

Checks the settings, the bucket, then uploads, reads and deletes a tiny
test image. Prints Supabase's own answer at each step. Never prints the
key itself, so the output is safe to share.
"""
import io
import urllib.error
import urllib.request
import uuid

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from PIL import Image

from apps.profile.models import Profile
from apps.profile.storage import USER_AGENT, StorageError, SupabaseStorage, describe_key

HINTS = {
    400: "400 + 'Bucket not found': run the bucket SQL (SETUP.md step 3) and check SUPABASE_AVATAR_BUCKET.\n"
         "400 + 'mime type': run the bucket SQL again to reset allowed types.\n"
         "400 + 'authorization' / 'jwt' / 'signature': the key is wrong, copy the secret key again.",
    401: "Supabase rejected the key. Copy the secret (sb_secret_...) or legacy service_role key again.",
    403: "Not allowed. Usually the anon/publishable key was pasted instead of the secret key.",
    404: "Not found. Check SUPABASE_URL (https://<ref>.supabase.co, no trailing /) and the bucket name.",
    413: "File too large for the bucket. Run the bucket SQL again (2 MB limit).",
}


class Command(BaseCommand):
    help = "Diagnose Supabase Storage for profile pictures (upload, read, delete a test image)."

    def ok(self, text):
        self.stdout.write(self.style.SUCCESS(f"  OK    {text}"))

    def fail(self, text, status=None):
        self.stdout.write(self.style.ERROR(f"  FAIL  {text}"))
        if status in HINTS:
            self.stdout.write(f"        hint: {HINTS[status]}")

    def handle(self, *args, **options):
        storage = Profile._meta.get_field("avatar").storage
        url = getattr(settings, "SUPABASE_URL", "")
        bucket = getattr(settings, "SUPABASE_AVATAR_BUCKET", "")
        key_kind, key_ok = describe_key(getattr(settings, "SUPABASE_SERVICE_ROLE_KEY", ""))

        self.stdout.write("1. Settings")
        self.stdout.write(f"  storage in use: {type(storage).__name__}")
        self.stdout.write(f"  SUPABASE_URL: {url or '(empty)'}")
        self.stdout.write(f"  SUPABASE_AVATAR_BUCKET: {bucket or '(empty)'}")
        self.stdout.write(f"  SUPABASE_SERVICE_ROLE_KEY: {key_kind}")
        if not isinstance(storage, SupabaseStorage):
            self.fail("Django is not using Supabase. Check the three .env lines (SETUP.md step 2), "
                      "save .env, then restart runserver.")
            return
        if storage.base_url != url:
            self.stdout.write(f"  note: SUPABASE_URL has extra parts; Kodo uses {storage.base_url}. "
                              f"You can shorten the .env line to exactly that.")
        if not key_ok:
            self.fail("This key cannot upload. Use the secret key (SETUP.md step 1).")
            return
        self.ok("settings look right")

        self.stdout.write("2. Bucket")
        try:
            status, body = storage._request("GET", f"{storage.base_url}/storage/v1/bucket/{storage.bucket}")
        except StorageError as exc:
            self.fail(str(exc))
            self.stdout.write("        hint: check SUPABASE_URL and your internet connection. "
                              "'CERTIFICATE_VERIFY_FAILED' means Python can't verify HTTPS: run "
                              "pip install --upgrade certifi and try again.")
            return
        text = body[:300].decode("utf-8", "replace")
        if status != 200:
            self.fail(f"Supabase answered {status}: {text}", status)
            return
        if '"public":true' not in text.replace(" ", ""):
            self.fail(f"bucket exists but is not public: {text}. Run the bucket SQL again.")
            return
        self.ok(f"bucket '{storage.bucket}' exists and is public")

        self.stdout.write("3. Upload a test image")
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), (242, 163, 59)).save(buf, "PNG")
        test_file = ContentFile(buf.getvalue(), name="check.png")
        test_file.content_type = "image/png"
        name = f"avatars/_check/{uuid.uuid4().hex}.png"
        try:
            storage.save(name, test_file)
        except StorageError as exc:
            status = next((code for code in HINTS if f"({code})" in str(exc)), None)
            self.fail(str(exc), status)
            return
        self.ok(f"uploaded {name}")

        self.stdout.write("4. Read it through the public URL (what browsers do)")
        public_url = storage.url(name)
        try:
            request = urllib.request.Request(public_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=10) as response:
                self.ok(f"{response.status} {public_url}")
        except urllib.error.HTTPError as exc:
            self.fail(f"{exc.code} {public_url}", exc.code)
        except (urllib.error.URLError, OSError) as exc:
            self.fail(f"{exc} {public_url}")

        self.stdout.write("5. Delete it")
        try:
            storage.delete(name)
            self.ok("deleted")
        except StorageError as exc:
            self.fail(str(exc))
            return

        self.stdout.write(self.style.SUCCESS("Avatar storage works. If an upload still fails, "
                                             "copy the 'Avatar upload failed' line from the runserver window."))
