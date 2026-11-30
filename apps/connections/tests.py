# apps/connections/tests.py
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from . import services
from .models import Connection


def act(client, action, username, **extra):
    return client.post(reverse("connection_action", args=[action, username]), extra)


class Base(TestCase):
    def setUp(self):
        self.ana = User.objects.create_user("ana", email="ana-secret@example.com", password="pass12345!")
        self.ben = User.objects.create_user("ben", email="ben-secret@example.com", password="pass12345!")
        self.cy = User.objects.create_user("cy", email="cy@example.com", password="pass12345!")
        self.ana.profile.bio = "linked lists forever"
        self.ana.profile.save()

    def login(self, user):
        self.client.force_login(user)

    def row(self, a, b):
        return Connection.pair(a, b).first()

    def page(self, user, **params):
        self.login(user)
        return self.client.get(reverse("connections"), params)


class DatabaseConstraintTests(Base):
    def test_no_self_connection(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Connection.objects.create(from_user=self.ana, to_user=self.ana)

    def test_one_row_per_pair_in_either_direction(self):
        Connection.objects.create(from_user=self.ana, to_user=self.ben)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Connection.objects.create(from_user=self.ana, to_user=self.ben)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Connection.objects.create(from_user=self.ben, to_user=self.ana)

    def test_status_must_be_known(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Connection.objects.create(from_user=self.ana, to_user=self.ben, status="blocked")


class WorkflowTests(Base):
    def test_full_workflow(self):
        # 1-3: ana finds ben, sends a request, sees "Request sent"
        response = self.page(self.ana, q="be")
        self.assertEqual(response.context["results"][0]["state"], services.NONE)
        self.assertContains(response, "Add connection")
        response = act(self.client, "send", "ben", next=reverse("connections") + "?q=be")
        self.assertRedirects(response, reverse("connections") + "?q=be")
        response = self.page(self.ana, q="be")
        self.assertEqual(response.context["results"][0]["state"], services.OUTGOING)
        self.assertContains(response, "Request sent")
        self.assertEqual([i["person"] for i in response.context["outgoing"]], [self.ben])

        # 4-5: ben sees it under incoming and accepts
        response = self.page(self.ben)
        self.assertEqual([i["person"] for i in response.context["incoming"]], [self.ana])
        self.assertContains(response, "Accept")
        act(self.client, "accept", "ana")

        # 6: both lists show the other person, no pending left
        for me, other in ((self.ana, self.ben), (self.ben, self.ana)):
            response = self.page(me)
            self.assertEqual([i["person"] for i in response.context["connections"]], [other])
            self.assertEqual(response.context["incoming"], [])
            self.assertEqual(response.context["outgoing"], [])

        # 7: both can open each other's public profile, which shows "Connected"
        self.login(self.ana)
        response = self.client.get(reverse("public_profile", args=["ben"]))
        self.assertEqual(response.context["connection_state"], services.CONNECTED)
        self.assertContains(response, "Connected")
        self.login(self.ben)
        self.assertEqual(self.client.get(reverse("public_profile", args=["ana"])).status_code, 200)

    def test_decline_is_kept_and_blocks_repeat_requests(self):
        services.send_request(self.ana, self.ben)
        self.login(self.ben)
        act(self.client, "decline", "ana")
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.DECLINED)
        # ana sees "Request declined" and can't ask again
        self.assertEqual(services.state_between(self.ana, self.ben), services.DECLINED)
        self.login(self.ana)
        act(self.client, "send", "ben")
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.DECLINED)
        self.assertNotContains(self.page(self.ana, q="ben"), "Add connection")
        # declined requests don't show up as pending for either side
        self.assertEqual(self.page(self.ana).context["outgoing"], [])
        self.assertEqual(self.page(self.ben).context["incoming"], [])

    def test_decliner_can_still_send_their_own_request(self):
        services.send_request(self.ana, self.ben)
        services.decline_request(self.ben, self.ana)
        self.assertEqual(services.state_between(self.ben, self.ana), services.NONE)
        result = services.send_request(self.ben, self.ana)
        self.assertTrue(result.ok)
        row = self.row(self.ana, self.ben)
        self.assertEqual((row.from_user, row.to_user, row.status), (self.ben, self.ana, Connection.PENDING))
        self.assertEqual(Connection.objects.count(), 1)

    def test_cancel_pending_request(self):
        services.send_request(self.ana, self.ben)
        self.login(self.ana)
        act(self.client, "cancel", "ben")
        self.assertIsNone(self.row(self.ana, self.ben))
        self.assertEqual(self.page(self.ben).context["incoming"], [])

    def test_remove_connection_updates_both_sides(self):
        services.send_request(self.ana, self.ben)
        services.accept_request(self.ben, self.ana)
        self.login(self.ben)
        act(self.client, "remove", "ana")
        self.assertIsNone(self.row(self.ana, self.ben))
        self.assertEqual(self.page(self.ana).context["connections"], [])
        self.assertEqual(self.page(self.ben).context["connections"], [])
        # after removing, either side may ask again
        self.assertTrue(services.send_request(self.ana, self.ben).ok)

    def test_nav_badge_counts_incoming(self):
        services.send_request(self.ana, self.cy)
        services.send_request(self.ben, self.cy)
        response = self.page(self.cy)
        self.assertContains(response, 'class="nav__badge mono" aria-hidden="true">2</span>')
        self.assertContains(response, "2 pending requests")
        response = self.page(self.ana)
        self.assertNotContains(response, "nav__badge")


class EdgeCaseTests(Base):
    def test_connect_with_yourself(self):
        self.login(self.ana)
        act(self.client, "send", "ana")
        act(self.client, "send", "ANA")
        self.assertEqual(Connection.objects.count(), 0)
        self.assertFalse(services.send_request(self.ana, self.ana).ok)
        response = self.page(self.ana, q="ana")
        self.assertEqual(response.context["results"][0]["state"], services.SELF)
        self.assertNotContains(response, "Add ana as a connection")

    def test_duplicate_request(self):
        self.assertTrue(services.send_request(self.ana, self.ben).ok)
        result = services.send_request(self.ana, self.ben)
        self.assertFalse(result.ok)
        self.assertIn("already sent", result.message)
        self.assertEqual(Connection.objects.count(), 1)

    def test_request_to_someone_already_connected(self):
        services.send_request(self.ana, self.ben)
        services.accept_request(self.ben, self.ana)
        for a, b in ((self.ana, self.ben), (self.ben, self.ana)):
            result = services.send_request(a, b)
            self.assertFalse(result.ok)
            self.assertIn("already connected", result.message)
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.ACCEPTED)

    def test_requests_both_ways_become_a_connection(self):
        services.send_request(self.ana, self.ben)
        result = services.send_request(self.ben, self.ana)
        self.assertTrue(result.ok)
        self.assertEqual(Connection.objects.count(), 1)
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.ACCEPTED)

    def test_insert_race_is_resolved(self):
        """ben's request lands between ana's read and ana's insert: the
        first read sees no row, the insert hits the unique constraint, and
        the retry finds ben's request and accepts it."""
        Connection.objects.create(from_user=self.ben, to_user=self.ana)
        real_pair = Connection.pair
        calls = []

        def stale_first_read(a, b):
            calls.append(1)
            if len(calls) == 1:
                return Connection.objects.none()
            return real_pair(a, b)

        Connection.pair = staticmethod(stale_first_read)
        try:
            result = services.send_request(self.ana, self.ben)
        finally:
            Connection.pair = staticmethod(real_pair)
        self.assertEqual(len(calls), 2)
        self.assertTrue(result.ok)
        self.assertEqual(Connection.objects.count(), 1)
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.ACCEPTED)

    def test_cancel_or_accept_something_already_handled(self):
        services.send_request(self.ana, self.ben)
        services.accept_request(self.ben, self.ana)
        # ana's old "Cancel" button from a stale tab
        self.login(self.ana)
        response = act(self.client, "cancel", "ben")
        self.assertContains(self.client.get(response.url), "already handled")
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.ACCEPTED)
        # ben presses Accept / Decline again
        self.assertFalse(services.accept_request(self.ben, self.ana).ok)
        self.assertFalse(services.decline_request(self.ben, self.ana).ok)
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.ACCEPTED)
        # accept after the sender cancelled
        services.remove_connection(self.ana, self.ben)
        services.send_request(self.ana, self.ben)
        services.cancel_request(self.ana, self.ben)
        self.assertFalse(services.accept_request(self.ben, self.ana).ok)
        self.assertIsNone(self.row(self.ana, self.ben))

    def test_decline_after_decline(self):
        services.send_request(self.ana, self.ben)
        self.assertTrue(services.decline_request(self.ben, self.ana).ok)
        self.assertFalse(services.decline_request(self.ben, self.ana).ok)
        self.assertFalse(services.accept_request(self.ben, self.ana).ok)

    def test_search_for_nonexistent_user(self):
        response = self.page(self.ana, q="zzz-nobody")
        self.assertEqual(response.context["results"], [])
        self.assertContains(response, "No Kodo user matches")
        self.login(self.ana)
        response = act(self.client, "send", "zzz-nobody")
        self.assertContains(self.client.get(response.url), "no Kodo user called")
        self.assertEqual(Connection.objects.count(), 0)

    def test_empty_states(self):
        response = self.page(self.cy)
        self.assertContains(response, "Type a username")
        self.assertContains(response, "No connections yet")
        self.assertContains(response, "No requests waiting for you.")
        self.assertContains(response, "You have no pending requests.")


class PermissionTests(Base):
    def test_cannot_accept_or_decline_your_own_outgoing_request(self):
        services.send_request(self.ana, self.ben)
        self.login(self.ana)
        act(self.client, "accept", "ben")
        act(self.client, "decline", "ben")
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.PENDING)

    def test_recipient_cannot_cancel_and_outsider_cannot_touch(self):
        services.send_request(self.ana, self.ben)
        self.login(self.ben)
        act(self.client, "cancel", "ana")  # cancel is the sender's
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.PENDING)
        self.login(self.cy)  # cy has no row with either of them
        for action in ("accept", "decline", "cancel", "remove"):
            act(self.client, action, "ana")
            act(self.client, action, "ben")
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.PENDING)
        self.assertEqual(Connection.objects.count(), 1)

    def test_remove_needs_an_accepted_connection(self):
        services.send_request(self.ana, self.ben)
        self.assertFalse(services.remove_connection(self.ben, self.ana).ok)
        self.assertEqual(self.row(self.ana, self.ben).status, Connection.PENDING)

    def test_actions_need_post_and_login(self):
        self.login(self.ana)
        response = self.client.get(reverse("connection_action", args=["send", "ben"]))
        self.assertEqual(response.status_code, 405)
        self.client.logout()
        response = act(self.client, "send", "ben")
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)
        self.assertEqual(Connection.objects.count(), 0)
        self.assertEqual(self.client.get(reverse("connections")).status_code, 302)

    def test_unknown_action(self):
        self.login(self.ana)
        self.assertEqual(act(self.client, "block", "ben").status_code, 404)

    def test_csrf_is_enforced(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.ana)
        self.assertEqual(act(client, "send", "ben").status_code, 403)

    def test_next_must_stay_on_site(self):
        self.login(self.ana)
        response = act(self.client, "send", "ben", next="https://evil.example.com/")
        self.assertRedirects(response, reverse("connections"), fetch_redirect_response=False)

    def test_inactive_users_hidden_and_unreachable(self):
        services.send_request(self.ana, self.ben)
        services.accept_request(self.ben, self.ana)
        services.send_request(self.cy, self.ana)
        self.ben.is_active = False
        self.ben.save()
        self.cy.is_active = False
        self.cy.save()
        response = self.page(self.ana, q="b")
        self.assertEqual(response.context["results"], [])
        self.assertEqual(response.context["connections"], [])
        self.assertEqual(response.context["incoming"], [])
        self.assertNotContains(response, "nav__badge")
        act(self.client, "remove", "ben")
        self.assertIsNotNone(self.row(self.ana, self.ben))  # 404-style: nothing changed


class PrivacyTests(Base):
    def test_pages_never_show_email(self):
        services.send_request(self.ana, self.ben)
        for user, params in ((self.ben, {"q": "a"}), (self.ana, {"q": "b"})):
            response = self.page(user, **params)
            self.assertNotContains(response, "ana-secret@example.com")
            self.assertNotContains(response, "ben-secret@example.com")
        response = self.client.get(reverse("connections"), {"q": "a", "partial": "results"})
        self.assertNotContains(response, "secret@example.com")

    def test_results_show_public_profile_info(self):
        response = self.page(self.ben, q="ana")
        self.assertContains(response, "linked lists forever")
        self.assertContains(response, reverse("public_profile", args=["ana"]))

    def test_partial_results_render_alone(self):
        self.login(self.ben)
        response = self.client.get(reverse("connections"), {"q": "an", "partial": "results"})
        self.assertNotContains(response, "<html")
        self.assertContains(response, "ana")
        # buttons in live results come back to the full page, never the fragment
        self.assertContains(response, 'name="next" value="/connections/?q=an"')


class NavTests(Base):
    def test_nav_item_and_active_state(self):
        response = self.page(self.ana)
        self.assertContains(response, 'href="/connections/" data-tooltip="Connections" aria-current="page"')
        self.login(self.ana)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, 'href="/connections/" data-tooltip="Connections">')

    def test_old_people_search_redirects(self):
        self.login(self.ana)
        response = self.client.get(reverse("user_search"), {"q": "be"})
        self.assertRedirects(response, reverse("connections") + "?q=be")
        self.assertRedirects(self.client.get(reverse("user_search")), reverse("connections"))

    def test_profile_page_has_no_search_anymore(self):
        self.login(self.ana)
        response = self.client.get(reverse("profile"))
        self.assertNotContains(response, 'role="search"')
        self.assertContains(response, "Open Connections")


class ConcurrentRequestTests(TransactionTestCase):
    """Real threads on a real database: only meaningful on Postgres."""

    def test_simultaneous_requests_make_one_connection(self):
        from django.db import connection as db
        if db.vendor != "postgresql":
            self.skipTest("needs Postgres for concurrent transactions")
        import threading
        from django.db import connections as all_connections
        ana = User.objects.create_user("ana", password="pass12345!")
        ben = User.objects.create_user("ben", password="pass12345!")
        barrier = threading.Barrier(2)
        results = []

        def send(a, b):
            try:
                barrier.wait()
                results.append(services.send_request(a, b))
            finally:
                all_connections.close_all()

        for _ in range(5):
            Connection.objects.all().delete()
            results.clear()
            threads = [threading.Thread(target=send, args=pair) for pair in ((ana, ben), (ben, ana))]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(Connection.objects.count(), 1)
            self.assertEqual(Connection.objects.get().status, Connection.ACCEPTED)
            self.assertTrue(all(r.ok for r in results))
