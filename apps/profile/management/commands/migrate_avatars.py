# apps/profile/management/commands/migrate_avatars.py
"""Copy profile pictures from local media/ to Supabase Storage.

    python manage.py migrate_avatars --dry-run
    python manage.py migrate_avatars

Each file keeps its stored name (e.g. "avatars/me.png"), so no database
row changes and every user keeps their picture. Local files are never
deleted; remove media/avatars yourself once the pictures show up.
Safe to run twice: files already in the bucket are skipped.
"""
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError

from apps.profile.avatars import inspect_image
from apps.profile.models import Profile
from apps.profile.storage import StorageError, SupabaseStorage, supabase_configured


class Command(BaseCommand):
    help = "Upload existing local avatars to the Supabase Storage bucket."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Only list what would be uploaded.")

    def handle(self, *args, dry_run=False, **options):
        if not supabase_configured():
            raise CommandError("Add SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY to .env first.")

        storage = SupabaseStorage()
        media_root = Path(settings.MEDIA_ROOT)
        uploaded = skipped = missing = 0

        for profile in Profile.objects.exclude(avatar="").exclude(avatar__isnull=True).select_related("user"):
            name = profile.avatar.name
            label = f"{profile.user.username}: {name}"
            local = media_root / name
            if not local.is_file():
                missing += 1
                self.stdout.write(self.style.WARNING(f"missing locally, left as is  {label}"))
                continue

            content = ContentFile(local.read_bytes(), name=local.name)
            try:
                _ext, content.content_type = inspect_image(content)
            except ValidationError as exc:
                missing += 1
                self.stdout.write(self.style.WARNING(f"not a supported image ({exc.messages[0]})  {label}"))
                continue

            if dry_run:
                self.stdout.write(f"would upload  {label}")
                continue
            try:
                storage.save(name, content)
            except StorageError as exc:
                if "409" in str(exc) or "Duplicate" in str(exc) or "already exists" in str(exc):
                    skipped += 1
                    self.stdout.write(f"already in bucket  {label}")
                    continue
                raise CommandError(f"Stopped at {label}: {exc}")
            uploaded += 1
            self.stdout.write(self.style.SUCCESS(f"uploaded  {label}"))

        self.stdout.write(f"Done. uploaded={uploaded} already_there={skipped} not_uploaded={missing}")
