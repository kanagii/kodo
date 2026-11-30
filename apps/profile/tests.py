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
