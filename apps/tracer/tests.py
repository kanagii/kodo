# apps/tracer/tests.py
import json

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import Code, TraceSession

SOURCE = "class Stack:\r\n    def push(self, x):\r\n\tpass  # tab kept\r\n\r\n\r\nflag = True\r\n"


class CopyCodeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="pass12345!")
        code = Code.objects.create(user=self.user, title="t", source_code=SOURCE, data_structure="stack")
        self.session = TraceSession.objects.create(code=code)
        self.url = reverse("tracer_session_detail", args=[self.session.id])

    def test_copy_button_and_exact_source_on_page(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertContains(response, 'id="copy-code"')
        html = response.content.decode()
        start = html.index('<script id="source-code-data" type="application/json">')
        start = html.index(">", start) + 1
        end = html.index("</script>", start)
        self.assertEqual(json.loads(html[start:end]), SOURCE)

    def test_copy_works_without_recorded_steps(self):
        # no TraceStep rows: the visualizer is hidden but copy must still work
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertContains(response, "No steps were recorded")
        self.assertContains(response, 'id="copy-code"')

    def test_source_with_script_tag_cannot_break_out(self):
        self.session.code.source_code = 'print("</script><b>x</b>")'
        self.session.code.save()
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertNotContains(response, "</script><b>x</b>")

    def test_other_users_cannot_view_or_copy(self):
        other = User.objects.create_user("bo", password="pass12345!")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 404)


class NavTests(TestCase):
    def test_active_item_marked(self):
        user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(user)
        response = self.client.get(reverse("tracer_history"))
        self.assertContains(response, 'href="/tracer/history/" data-tooltip="History" aria-current="page"')
        self.assertContains(response, 'aria-label="Settings"')
        self.assertContains(response, 'aria-label="Log out"')


class CodeThemeEndpointTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="pass12345!")
        self.client.force_login(self.user)
        self.url = reverse("tracer_code_theme")

    def test_pick_and_return_to_matching(self):
        response = self.client.post(self.url, {"code_theme": "monokai"})
        self.assertEqual(response.json(), {"code_theme": "monokai", "matching": False, "active": "monokai", "label": "Monokai"})
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.code_theme, "monokai")
        self.assertEqual(self.user.profile.theme, "kodo-dark")  # general theme untouched

        response = self.client.post(self.url, {"code_theme": ""})
        self.assertEqual(response.json()["active"], "kodo")
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.code_theme, "")

    def test_unknown_key_rejected(self):
        response = self.client.post(self.url, {"code_theme": "nope"})
        self.assertEqual(response.status_code, 400)
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.code_theme, "")

    def test_needs_login_and_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        response = self.client.post(self.url, {"code_theme": "monokai"})
        self.assertEqual(response.status_code, 302)

    def test_selector_only_on_tracer_editor(self):
        response = self.client.get(reverse("tracer_editor"))
        self.assertContains(response, 'id="codebox-theme-menu"')
        self.assertContains(response, 'data-value="tokyo-storm"')
        for name in ["dashboard", "profile", "settings", "tracer_history"]:
            self.assertNotContains(self.client.get(reverse(name)), "codebox-theme__menu")

    def test_tracer_shows_saved_choice_after_reopening(self):
        self.client.post(self.url, {"code_theme": "night-owl"})
        response = self.client.get(reverse("tracer_editor"))
        self.assertContains(response, 'data-code-theme="night-owl"')
        self.assertContains(response, 'data-choice="night-owl"')
