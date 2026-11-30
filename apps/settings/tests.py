# apps/settings/tests.py
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.profile.models import Profile


class ThemeSettingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(self.user)

    def test_every_theme_can_be_saved(self):
        for key, _label in Profile.THEME_CHOICES:
            response = self.client.post(reverse("settings"), {"change_theme": "1", "theme": key})
            self.assertRedirects(response, reverse("settings") + "?success=theme")
            self.user.profile.refresh_from_db()
            self.assertEqual(self.user.profile.theme, key)

    def test_unknown_theme_is_ignored(self):
        self.client.post(reverse("settings"), {"change_theme": "1", "theme": "<script>"})
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.theme, "kodo-dark")

    def test_picker_lists_all_themes_with_current_checked(self):
        response = self.client.get(reverse("settings"))
        for key, label in Profile.THEME_CHOICES:
            self.assertContains(response, f'data-theme="{key}"')
            self.assertContains(response, label)
        self.assertContains(response, 'value="kodo-dark" class="theme-picker__input"\n                           checked')

    def test_general_change_keeps_manual_codebox_theme(self):
        self.user.profile.code_theme = "monokai"
        self.user.profile.save()
        self.client.post(reverse("settings"), {"change_theme": "1", "theme": "sakura"})
        self.user.profile.refresh_from_db()
        self.assertEqual((self.user.profile.theme, self.user.profile.active_code_theme), ("sakura", "monokai"))

    def test_general_change_moves_matching_codebox_theme(self):
        self.client.post(reverse("settings"), {"change_theme": "1", "theme": "dracula"})
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.active_code_theme, "dracula")

    def test_no_codebox_selector_on_settings(self):
        response = self.client.get(reverse("settings"))
        self.assertNotContains(response, "codebox-theme__menu")
        self.assertNotContains(response, 'name="code_theme"')
