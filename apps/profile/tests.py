# apps/profile/tests.py
from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from . import themes
from .models import Profile


class ThemeDefaultTests(TestCase):
    def test_new_user_gets_kodo_classic(self):
        user = User.objects.create_user("ana", password="pass12345!")
        self.assertEqual(user.profile.theme, "kodo-dark")
        self.assertEqual(user.profile.code_theme, "")
        self.assertEqual(user.profile.active_code_theme, "kodo")

    def test_page_uses_saved_themes(self):
        user = User.objects.create_user("ana", password="pass12345!")
        user.profile.theme = "sakura"
        user.profile.code_theme = "dracula"
        user.profile.save()
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, 'data-theme="sakura" data-code-theme="dracula"')

    def test_anonymous_page_uses_default_theme(self):
        response = self.client.get(reverse("landing"))
        self.assertContains(response, 'data-theme="kodo-dark"')

    def test_user_without_profile_falls_back_to_default(self):
        user = User.objects.create_user("ana", password="pass12345!")
        Profile.objects.filter(user=user).delete()
        user = User.objects.get(pk=user.pk)
        self.client.force_login(user)
        response = self.client.get(reverse("tracer_history"))
        self.assertContains(response, 'data-theme="kodo-dark" data-code-theme="kodo"')


class ThemePairingTests(TestCase):
    def setUp(self):
        self.profile = User.objects.create_user("ana", password="pass12345!").profile

    def test_matching_follows_general_theme(self):
        for key, _label, _group, pair in themes.GENERAL_THEMES:
            self.profile.theme = key
            self.assertEqual(self.profile.active_code_theme, pair)

    def test_manual_choice_survives_general_change(self):
        self.profile.code_theme = "monokai"
        for key, *_ in themes.GENERAL_THEMES:
            self.profile.theme = key
            self.assertEqual(self.profile.active_code_theme, "monokai")

    def test_unknown_code_theme_falls_back_to_matching(self):
        self.profile.theme = "sakura"
        self.profile.code_theme = "gone-theme"
        self.assertEqual(self.profile.active_code_theme, "sakura")


class ThemeRegistryTests(TestCase):
    def _css(self, path):
        return (settings.BASE_DIR / path).read_text(encoding="utf-8")

    def test_every_general_theme_has_a_css_block(self):
        css = self._css("static/css/shared/base.css")
        for key, *_ in themes.GENERAL_THEMES:
            self.assertIn(f'[data-theme="{key}"]', css)

    def test_every_codebox_theme_has_a_css_block(self):
        css = self._css("static/css/shared/codebox-themes.css")
        for key, *_ in themes.CODE_THEMES:
            self.assertIn(f'[data-code-theme="{key}"]', css)

    def test_every_pair_is_a_real_codebox_theme(self):
        for key, _label, _group, pair in themes.GENERAL_THEMES:
            self.assertIn(pair, themes.CODE_KEYS, key)

    def test_keys_fit_the_columns(self):
        for key in themes.GENERAL_KEYS | themes.CODE_KEYS:
            self.assertLessEqual(len(key), 20, key)

    def test_requested_codebox_themes_exist(self):
        labels = " ".join(themes.CODE_LABELS.values())
        for name in ["Kodo Classic", "Catppuccin Mocha", "Catppuccin Macchiato", "Catppuccin Frappé",
                     "Catppuccin Latte", "Sakura", "Dracula", "Monokai", "Tokyo Night", "Ayu",
                     "One Dark Pro", "Night Owl", "GitHub", "Shades of Purple", "Noctis",
                     "Moonlight", "Panda", "City Lights"]:
            self.assertIn(name, labels)


class ThemeMigrationTests(TransactionTestCase):
    """0003 + 0004: old dark/light end up on the Kodo Classic palettes,
    code_theme starts blank (matching), and both steps reverse."""

    m0002 = [("profile", "0002_avatar_theme")]
    m0003 = [("profile", "0003_catppuccin_themes")]
    m0004 = [("profile", "0004_split_general_and_codebox_themes")]

    def _themes(self, state):
        Profile = MigrationExecutor(connection).loader.project_state(state).apps.get_model("profile", "Profile")
        return dict(Profile.objects.values_list("user__username", "theme"))

    def test_forwards_and_backwards(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.m0002)
        old_apps = executor.loader.project_state(self.m0002).apps
        OldUser = old_apps.get_model("auth", "User")
        OldProfile = old_apps.get_model("profile", "Profile")
        for name, theme in [("d", "dark"), ("l", "light")]:
            OldProfile.objects.create(user=OldUser.objects.create(username=name), theme=theme)

        MigrationExecutor(connection).migrate(self.m0003)
        self.assertEqual(self._themes(self.m0003), {"d": "mocha", "l": "latte"})

        MigrationExecutor(connection).migrate(self.m0004)
        self.assertEqual(self._themes(self.m0004), {"d": "kodo-dark", "l": "kodo-light"})
        Profile = MigrationExecutor(connection).loader.project_state(self.m0004).apps.get_model("profile", "Profile")
        self.assertEqual(set(Profile.objects.values_list("code_theme", flat=True)), {""})
        # a theme 0003 never had, to check the reverse fallback
        Profile.objects.filter(user__username="d").update(theme="sakura")

        MigrationExecutor(connection).migrate(self.m0003)
        self.assertEqual(self._themes(self.m0003), {"d": "mocha", "l": "latte"})

        MigrationExecutor(connection).migrate(self.m0002)
        self.assertEqual(self._themes(self.m0002), {"d": "dark", "l": "light"})

        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


# --- Increment 2: avatars, storage, stats, public profiles -----------------

import io
import os
import shutil
import tempfile
import urllib.error
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from PIL import Image

from apps.tracer.models import Code, TraceSession

from .avatars import MAX_AVATAR_BYTES, validate_avatar
from .stats import profile_stats
from .storage import StorageError, SupabaseStorage


def image_bytes(fmt="PNG", size=(8, 8)):
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 120, 40)).save(buf, fmt)
    return buf.getvalue()


def upload(name="me.png", data=None, content_type="image/png"):
    return SimpleUploadedFile(name, image_bytes() if data is None else data, content_type=content_type)


class AvatarValidationTests(TestCase):
    def test_accepts_supported_formats_and_fixes_the_extension(self):
        for fmt, ext, ctype in [("PNG", "png", "image/png"), ("JPEG", "jpg", "image/jpeg"),
                                ("WEBP", "webp", "image/webp"), ("GIF", "gif", "image/gif")]:
            file = validate_avatar(upload("whatever.bin", image_bytes(fmt), "application/octet-stream"))
            self.assertEqual(file.name, f"avatar.{ext}")
            self.assertEqual(file.content_type, ctype)

    def test_rejects_svg_even_with_an_image_content_type(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        with self.assertRaises(ValidationError):
            validate_avatar(upload("x.svg", svg, "image/svg+xml"))

    def test_rejects_a_renamed_non_image(self):
        with self.assertRaises(ValidationError):
            validate_avatar(upload("evil.png", b"MZ\x90\x00 not an image", "image/png"))

    def test_rejects_unsupported_image_format(self):
        with self.assertRaises(ValidationError):
            validate_avatar(upload("a.bmp", image_bytes("BMP"), "image/bmp"))

    def test_rejects_files_over_2mb(self):
        big = upload("big.png", image_bytes() + b"\0" * MAX_AVATAR_BYTES)
        with self.assertRaisesMessage(ValidationError, "2 MB"):
            validate_avatar(big)

    def test_rejects_huge_dimensions(self):
        with self.assertRaisesMessage(ValidationError, "too large"):
            validate_avatar(upload("wide.png", image_bytes("PNG", (5000, 4000))))

    def test_missing_file(self):
        with self.assertRaisesMessage(ValidationError, "Choose an image"):
            validate_avatar(None)


class AvatarUploadViewTests(TestCase):
    """Runs on local storage in a temp folder; Supabase calls are covered by
    SupabaseStorageTests with the network mocked."""

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        self.storage = FileSystemStorage(location=self.media, base_url="/media/")
        field = Profile._meta.get_field("avatar")
        patcher = mock.patch.object(field, "storage", self.storage)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ana = User.objects.create_user("ana", email="ana@example.com", password="pass12345!")
        self.ben = User.objects.create_user("ben", password="pass12345!")
        self.client.force_login(self.ana)

    def post_upload(self, file):
        return self.client.post(reverse("profile"), {"upload_avatar": "1", "avatar": file}, follow=True)

    def test_upload_goes_to_the_users_own_folder(self):
        self.post_upload(upload())
        self.ana.profile.refresh_from_db()
        name = self.ana.profile.avatar.name
        self.assertRegex(name, rf"^avatars/{self.ana.pk}/[0-9a-f]{{32}}\.png$")
        self.assertTrue(self.storage.exists(name))

    def test_replacing_deletes_the_old_file(self):
        self.post_upload(upload())
        self.ana.profile.refresh_from_db()
        first = self.ana.profile.avatar.name
        self.post_upload(upload("b.jpg", image_bytes("JPEG"), "image/jpeg"))
        self.ana.profile.refresh_from_db()
        self.assertNotEqual(self.ana.profile.avatar.name, first)
        self.assertFalse(self.storage.exists(first))

    def test_remove(self):
        self.post_upload(upload())
        self.ana.profile.refresh_from_db()
        name = self.ana.profile.avatar.name
        response = self.client.post(reverse("profile"), {"remove_avatar": "1"}, follow=True)
        self.assertContains(response, "Profile picture removed.")
        self.ana.profile.refresh_from_db()
        self.assertFalse(self.ana.profile.avatar)
        self.assertFalse(self.storage.exists(name))

    def test_invalid_file_shows_error_and_changes_nothing(self):
        response = self.post_upload(upload("x.png", b"not an image"))
        self.assertContains(response, "readable image")
        self.ana.profile.refresh_from_db()
        self.assertFalse(self.ana.profile.avatar)

    def test_storage_failure_keeps_the_old_picture(self):
        self.post_upload(upload())
        self.ana.profile.refresh_from_db()
        old = self.ana.profile.avatar.name
        with mock.patch.object(self.storage, "_save", side_effect=StorageError("down")), \
                self.assertLogs("apps.profile.views", "ERROR"):
            response = self.post_upload(upload())
        self.assertContains(response, "old one is unchanged")
        self.ana.profile.refresh_from_db()
        self.assertEqual(self.ana.profile.avatar.name, old)
        self.assertTrue(self.storage.exists(old))

    def test_only_your_own_profile_changes(self):
        self.post_upload(upload())
        self.client.post(reverse("profile"), {"save_profile": "1", "bio": "hi", "favorite_structure": "stack"})
        self.ben.profile.refresh_from_db()
        self.assertFalse(self.ben.profile.avatar)
        self.assertEqual(self.ben.profile.bio, "")

    def test_broken_image_falls_back_to_initial(self):
        self.post_upload(upload())
        response = self.client.get(reverse("profile"))
        self.assertContains(response, "this.nextElementSibling.hidden=false")


class FakeResponse:
    def __init__(self, status=200, body=b"{}"):
        self.status, self.body = status, body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SupabaseStorageTests(TestCase):
    URL = "https://abc.supabase.co"

    def storage(self, key="sb_secret_test"):
        return SupabaseStorage(url=self.URL + "/", key=key, bucket="avatars")

    def test_upload_request(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
            file = upload()
            file.content_type = "image/png"
            name = self.storage().save("avatars/7/abc.png", file)
        self.assertEqual(name, "avatars/7/abc.png")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, f"{self.URL}/storage/v1/object/avatars/avatars/7/abc.png")
        headers = {k.lower(): v for k, v in request.header_items()}
        self.assertEqual(headers["apikey"], "sb_secret_test")
        self.assertEqual(headers["x-upsert"], "false")
        self.assertEqual(headers["content-type"], "image/png")
        self.assertNotIn("authorization", headers)  # new secret keys go in apikey only

    def test_legacy_jwt_key_also_sent_as_bearer(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
            self.storage("eyJhbGciOi.fake.jwt").save("avatars/1/a.png", upload())
        headers = {k.lower(): v for k, v in urlopen.call_args.args[0].header_items()}
        self.assertEqual(headers["authorization"], "Bearer eyJhbGciOi.fake.jwt")

    def test_refused_upload_raises(self):
        error = urllib.error.HTTPError(self.URL, 413, "too big", {}, io.BytesIO(b'{"error":"Payload too large"}'))
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaisesMessage(StorageError, "413"):
                self.storage().save("avatars/1/a.png", upload())

    def test_network_failure_raises(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertRaises(StorageError):
                self.storage().save("avatars/1/a.png", upload())

    def test_delete_and_already_gone(self):
        for status in (200, 400, 404):
            with mock.patch("urllib.request.urlopen", return_value=FakeResponse(status)) as urlopen:
                self.storage().delete("avatars/1/a.png")
            self.assertEqual(urlopen.call_args.args[0].get_method(), "DELETE")

    def test_public_url(self):
        self.assertEqual(
            self.storage().url("avatars/1/a b.png"),
            f"{self.URL}/storage/v1/object/public/avatars/avatars/1/a%20b.png",
        )

    def test_key_never_rendered(self):
        user = User.objects.create_user("ana", password="pass12345!")
        user.profile.avatar.name = "avatars/1/a.png"
        user.profile.save()
        field = Profile._meta.get_field("avatar")
        with mock.patch.object(field, "storage", self.storage("sb_secret_DO_NOT_LEAK")):
            self.client.force_login(user)
            for url in [reverse("profile"), reverse("public_profile", args=["ana"]), reverse("dashboard")]:
                response = self.client.get(url)
                self.assertContains(response, f"{self.URL}/storage/v1/object/public/avatars/avatars/1/a.png")
                self.assertNotContains(response, "sb_secret_DO_NOT_LEAK")


def make_trace(user, structure="stack", predicted=("", ""), actual=("", ""), error="", saved=False):
    code = Code.objects.create(user=user, title="t", source_code="x = 1", data_structure=structure)
    return TraceSession.objects.create(
        code=code,
        predicted_time_complexity=predicted[0], predicted_space_complexity=predicted[1],
        actual_time_complexity=actual[0], actual_space_complexity=actual[1],
        error_message=error, is_saved=saved,
    )


class ProfileStatsTests(TestCase):
    def setUp(self):
        self.ana = User.objects.create_user("ana", password="pass12345!")
        self.ben = User.objects.create_user("ben", password="pass12345!")

    def test_no_activity(self):
        stats = profile_stats(self.ana)
        self.assertEqual(stats["traces"], 0)
        self.assertIsNone(stats["accuracy"]["pct"])
        self.assertEqual(stats["structures_tried"], 0)

    def test_counts_only_this_users_traces(self):
        make_trace(self.ana, "stack", saved=True)
        make_trace(self.ana, "queue", error="boom")
        make_trace(self.ben, "array")
        stats = profile_stats(self.ana, "queue")
        self.assertEqual((stats["traces"], stats["saved"], stats["clean"]), (2, 1, 1))
        by_key = {s["key"]: s for s in stats["structures"]}
        self.assertEqual(by_key["stack"]["count"], 1)
        self.assertEqual(by_key["array"]["count"], 0)
        self.assertTrue(by_key["queue"]["is_favorite"])
        self.assertEqual(stats["structures_tried"], 2)

    def test_big_o_accuracy(self):
        make_trace(self.ana, predicted=("O(n)", "O(1)"), actual=("O(n)", "O(n)"))     # 1 of 2
        make_trace(self.ana, predicted=("O(1)", ""), actual=("O(1)", "O(1)"))         # 1 of 1, space ungraded
        make_trace(self.ana, predicted=("O(n)", "O(n)"), error="boom")                # crashed: ungraded
        make_trace(self.ana, predicted=("", ""), actual=("O(n)", "O(1)"))             # no guess: ungraded
        acc = profile_stats(self.ana)["accuracy"]
        self.assertEqual((acc["time"]["correct"], acc["time"]["total"]), (2, 2))
        self.assertEqual((acc["space"]["correct"], acc["space"]["total"]), (0, 1))
        self.assertEqual((acc["correct"], acc["total"], acc["pct"]), (2, 3, 67))

    def test_profile_page_shows_real_numbers(self):
        make_trace(self.ana, predicted=("O(n)", ""), actual=("O(n)", "O(1)"))
        make_trace(self.ana)
        self.client.force_login(self.ana)
        response = self.client.get(reverse("profile"))
        self.assertEqual(response.context["stats"]["traces"], 2)
        self.assertContains(response, "100%")
        self.assertContains(response, "1 of 1 guess right")

    def test_dashboard_and_profile_agree(self):
        make_trace(self.ana, predicted=("O(n)", "O(1)"), actual=("O(n)", "O(n)"))
        self.client.force_login(self.ana)
        dash = self.client.get(reverse("dashboard")).context
        prof = self.client.get(reverse("profile")).context["stats"]
        self.assertEqual(dash["stats"]["traces"], prof["traces"])
        self.assertEqual(dash["stats"]["accuracy"], prof["accuracy"]["pct"])
        self.assertEqual(dash["accuracy"]["time"], prof["accuracy"]["time"])


class PublicProfileTests(TestCase):
    def setUp(self):
        self.ana = User.objects.create_user("ana", email="ana-secret@example.com", password="pass12345!")
        self.ana.profile.bio = "linked lists forever"
        self.ana.profile.favorite_structure = "linked_list"
        self.ana.profile.theme = "sakura"
        self.ana.profile.save()
        make_trace(self.ana, predicted=("O(n)", ""), actual=("O(n)", ""))
        self.ben = User.objects.create_user("ben", email="ben@example.com", password="pass12345!")
        self.client.force_login(self.ben)

    def test_shows_public_fields_and_stats(self):
        response = self.client.get(reverse("public_profile", args=["ana"]))
        self.assertContains(response, "linked lists forever")
        self.assertContains(response, "★ Linked Lists")
        self.assertEqual(response.context["stats"]["traces"], 1)
        self.assertFalse(response.context["is_owner"])
        self.assertNotContains(response, "Edit profile")

    def test_hides_private_fields(self):
        response = self.client.get(reverse("public_profile", args=["ana"]))
        self.assertNotContains(response, "ana-secret@example.com")
        self.assertNotContains(response, 'name="upload_avatar"')
        # only the nav's log-out form and the connect button, never a profile edit form
        self.assertContains(response, 'method="post"', count=2)
        self.assertContains(response, 'action="/connections/send/ana/"')
        self.assertNotContains(response, 'name="save_profile"')
        # the page uses the viewer's theme, not ana's saved setting
        self.assertNotContains(response, 'data-theme="sakura"')

    def test_cannot_post_to_someone_elses_profile(self):
        response = self.client.post(reverse("public_profile", args=["ana"]), {"save_profile": "1", "bio": "hacked"})
        self.assertEqual(response.status_code, 405)
        self.ana.profile.refresh_from_db()
        self.assertEqual(self.ana.profile.bio, "linked lists forever")

    def test_no_favorite_shows_no_star(self):
        response = self.client.get(reverse("public_profile", args=["ben"]))
        self.assertNotContains(response, "Not set yet")

    def test_case_insensitive_lookup(self):
        self.assertEqual(self.client.get(reverse("public_profile", args=["ANA"])).status_code, 200)

    def test_unknown_and_inactive_users_get_404(self):
        response = self.client.get(reverse("public_profile", args=["nobody"]))
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "No profile called", status_code=404)
        self.ana.is_active = False
        self.ana.save()
        self.assertEqual(self.client.get(reverse("public_profile", args=["ana"])).status_code, 404)

    def test_user_without_profile_row(self):
        Profile.objects.filter(user=self.ana).delete()
        response = self.client.get(reverse("public_profile", args=["ana"]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Profile.objects.filter(user=self.ana).exists())  # viewing never writes

    def test_owner_sees_edit_link(self):
        self.client.force_login(self.ana)
        response = self.client.get(reverse("public_profile", args=["ana"]))
        self.assertTrue(response.context["is_owner"])
        self.assertContains(response, "Edit profile")

    def test_login_required(self):
        self.client.logout()
        response = self.client.get(reverse("public_profile", args=["ana"]))
        self.assertEqual(response.status_code, 302)

    def test_search(self):
        # Search moved to the Connections page; the old URL forwards there.
        User.objects.create_user("anabelle", email="x@example.com", password="pass12345!", is_active=False)
        response = self.client.get(reverse("user_search"), {"q": "AN"}, follow=True)
        self.assertEqual(response.redirect_chain[-1][0], reverse("connections") + "?q=AN")
        self.assertEqual([r["person"].username for r in response.context["results"]], ["ana"])
        self.assertContains(response, reverse("public_profile", args=["ana"]))
        self.assertNotContains(response, "ana-secret@example.com")

    def test_own_profile_links_to_public_page(self):
        self.client.force_login(self.ana)
        response = self.client.get(reverse("profile"))
        self.assertContains(response, reverse("public_profile", args=["ana"]))
        self.assertContains(response, "ana-secret@example.com")  # private details, owner only


@override_settings(SUPABASE_URL="https://abc.supabase.co", SUPABASE_SERVICE_ROLE_KEY="sb_secret_test")
class MigrateAvatarsCommandTests(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        os.makedirs(os.path.join(self.media, "avatars"))
        with open(os.path.join(self.media, "avatars", ".jfif"), "wb") as fh:
            fh.write(image_bytes("JPEG"))
        self.ana = User.objects.create_user("ana", password="pass12345!")
        Profile.objects.filter(user=self.ana).update(avatar="avatars/.jfif")
        self.ben = User.objects.create_user("ben", password="pass12345!")
        Profile.objects.filter(user=self.ben).update(avatar="avatars/gone.png")

    def run_command(self, *args, response=None, side_effect=None):
        out = io.StringIO()
        with override_settings(MEDIA_ROOT=self.media), \
                mock.patch("urllib.request.urlopen", return_value=response or FakeResponse(), side_effect=side_effect) as urlopen:
            call_command("migrate_avatars", *args, stdout=out)
        return out.getvalue(), urlopen

    def test_uploads_under_the_same_name_and_keeps_rows(self):
        out, urlopen = self.run_command()
        self.assertEqual(urlopen.call_count, 1)
        request = urlopen.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/storage/v1/object/avatars/avatars/.jfif"))
        self.assertEqual(dict((k.lower(), v) for k, v in request.header_items())["content-type"], "image/jpeg")
        self.assertIn("uploaded=1", out)
        self.assertIn("missing locally", out)
        self.ana.profile.refresh_from_db()
        self.assertEqual(self.ana.profile.avatar.name, "avatars/.jfif")

    def test_dry_run_uploads_nothing(self):
        out, urlopen = self.run_command("--dry-run")
        self.assertEqual(urlopen.call_count, 0)
        self.assertIn("would upload", out)

    def test_already_uploaded_is_skipped(self):
        error = urllib.error.HTTPError("u", 400, "dup", {}, io.BytesIO(b'{"statusCode":"409","error":"Duplicate"}'))
        out, _ = self.run_command(side_effect=error)
        self.assertIn("already_there=1", out)

    @override_settings(SUPABASE_URL="")
    def test_needs_settings(self):
        with self.assertRaises(CommandError):
            call_command("migrate_avatars")


class StorageSetupTests(TestCase):
    """Fixes after the first real run: a pasted .../rest/v1 URL sent uploads
    to the database API (PGRST125)."""

    def test_url_is_reduced_to_the_project_root(self):
        from .storage import normalize_supabase_url
        for pasted in ["https://abc.supabase.co", "https://abc.supabase.co/", "https://abc.supabase.co/rest/v1/",
                       " https://abc.supabase.co/rest/v1 ", '"https://abc.supabase.co"']:
            self.assertEqual(normalize_supabase_url(pasted), "https://abc.supabase.co", pasted)

    def test_rest_v1_url_uploads_to_storage(self):
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
            SupabaseStorage(url="https://abc.supabase.co/rest/v1/", key="sb_secret_x", bucket="avatars").save(
                "avatars/1/a.png", upload())
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://abc.supabase.co/storage/v1/object/avatars/avatars/1/a.png")
        self.assertEqual(request.get_header("User-agent"), "kodo-django/1.0")

    @override_settings(SUPABASE_URL="abc.supabase.co", SUPABASE_SERVICE_ROLE_KEY="sb_secret_x")
    def test_bad_url_stops_with_a_clear_message(self):
        from django.core.exceptions import ImproperlyConfigured
        from .storage import avatar_storage
        with self.assertRaisesMessage(ImproperlyConfigured, "https://<project-ref>.supabase.co"):
            avatar_storage()

    def test_describe_key(self):
        import base64
        import json
        from .storage import describe_key

        def jwt(role):
            body = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
            return f"eyJhbGciOiJIUzI1NiJ9.{body}.sig"

        self.assertTrue(describe_key("sb_secret_abc")[1])
        self.assertTrue(describe_key(jwt("service_role"))[1])
        self.assertFalse(describe_key(jwt("anon"))[1])
        self.assertFalse(describe_key("sb_publishable_abc")[1])
        self.assertFalse(describe_key("")[1])
        self.assertNotIn("sb_secret_abc", describe_key("sb_secret_abc")[0])

    def test_check_command_happy_path(self):
        bucket = FakeResponse(200, b'{"id":"avatars","public":true}')
        field = Profile._meta.get_field("avatar")
        storage = SupabaseStorage(url="https://abc.supabase.co", key="sb_secret_x", bucket="avatars")
        out = io.StringIO()
        with override_settings(SUPABASE_URL="https://abc.supabase.co", SUPABASE_SERVICE_ROLE_KEY="sb_secret_x",
                               SUPABASE_AVATAR_BUCKET="avatars"), \
                mock.patch.object(field, "storage", storage), \
                mock.patch("urllib.request.urlopen", side_effect=[bucket, FakeResponse(), FakeResponse(), FakeResponse()]):
            call_command("check_avatar_storage", stdout=out)
        text = out.getvalue()
        self.assertIn("Avatar storage works", text)
        self.assertNotIn("sb_secret_x", text)

    def test_check_command_reports_wrong_path(self):
        field = Profile._meta.get_field("avatar")
        storage = SupabaseStorage(url="https://abc.supabase.co", key="sb_secret_x", bucket="avatars")
        error = urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b'{"error":"Bucket not found"}'))
        out = io.StringIO()
        with override_settings(SUPABASE_URL="https://abc.supabase.co", SUPABASE_SERVICE_ROLE_KEY="sb_secret_x"), \
                mock.patch.object(field, "storage", storage), \
                mock.patch("urllib.request.urlopen", side_effect=error):
            call_command("check_avatar_storage", stdout=out)
        self.assertIn("FAIL", out.getvalue())
        self.assertIn("Bucket not found", out.getvalue())

    def test_debug_shows_upload_error_details(self):
        user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(user)
        field = Profile._meta.get_field("avatar")
        with mock.patch.object(field.storage, "save", side_effect=StorageError("Upload refused (404): PGRST125")), \
                self.assertLogs("apps.profile.views", "ERROR"), override_settings(DEBUG=True):
            response = self.client.post(reverse("profile"), {"upload_avatar": "1", "avatar": upload()}, follow=True)
        self.assertContains(response, "PGRST125")
        self.assertContains(response, "check_avatar_storage")

    def test_formats_note_is_shown(self):
        user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(user)
        response = self.client.get(reverse("profile"))
        self.assertContains(response, "JPG / JPEG / JFIF, PNG, WebP or GIF")
        self.assertContains(response, "Max size:")

    def test_jfif_is_accepted(self):
        file = validate_avatar(upload(".jfif", image_bytes("JPEG"), "image/pjpeg"))
        self.assertEqual(file.content_type, "image/jpeg")
