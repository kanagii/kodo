# apps/landing/tests.py
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse


class LandingRedirectTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ana", password="pass12345!")

    def test_anonymous_user_sees_landing_page(self):
        response = self.client.get(reverse("landing"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "landing/landing.html")

    def test_logged_in_user_goes_to_dashboard(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("landing"))
        self.assertRedirects(response, reverse("dashboard"))

    def test_login_redirects_to_dashboard(self):
        response = self.client.post(reverse("login"), {"username": "ana", "password": "pass12345!"})
        self.assertRedirects(response, reverse("dashboard"))

    def test_login_honours_next(self):
        response = self.client.post(
            reverse("login") + "?next=" + reverse("tracer_history"),
            {"username": "ana", "password": "pass12345!"},
        )
        self.assertRedirects(response, reverse("tracer_history"))

    def test_logged_in_user_skips_login_and_register_pages(self):
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse("login")), reverse("dashboard"))
        self.assertRedirects(self.client.get(reverse("register")), reverse("dashboard"))

    def test_register_then_lands_on_dashboard(self):
        response = self.client.post(reverse("register"), {
            "username": "newbie", "password1": "Sup3r-secret-pw", "password2": "Sup3r-secret-pw",
        })
        self.assertRedirects(response, reverse("dashboard"))

    def test_protected_pages_still_need_login(self):
        for name in ["dashboard", "profile", "settings", "tracer_editor", "tracer_history"]:
            response = self.client.get(reverse(name))
            self.assertRedirects(response, reverse("login") + "?next=" + reverse(name))

    def test_logout_returns_to_landing_without_loop(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("logout"), follow=True)
        self.assertEqual(response.redirect_chain, [(reverse("landing"), 302)])
        self.assertTemplateUsed(response, "landing/landing.html")


class LandingContentTests(TestCase):
    def test_landing_has_demo_and_ctas(self):
        response = self.client.get(reverse("landing"))
        self.assertContains(response, 'id="demo"')
        self.assertContains(response, "js/shared/highlight.js")
        self.assertContains(response, "js/shared/motion.js")
        self.assertContains(response, 'href="%s"' % reverse("register"))
        self.assertContains(response, 'href="#how-it-works"')
        self.assertContains(response, 'id="how-it-works"')

    def test_landing_only_advertises_built_structures(self):
        content = self.client.get(reverse("landing")).content.decode().lower()
        for name in ["array", "linked list", "stack", "queue", "tree"]:
            self.assertIn(name, content)
        self.assertNotIn("graph", content)
