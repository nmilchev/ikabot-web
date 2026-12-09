"""N-314: the notes list — "Todas" shows every note, the most recent come first, "Abertas" has its card, and the page
links (missing before: only the first 30 notes could be seen) keep the filters."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.notes.models import Note


class NotesListTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        for i in range(31):
            Note.objects.create(title=f"autorizada {i}", status="authorized")
        self.open = Note.objects.create(title="nota aberta nova", status="open")
        self.done = Note.objects.create(title="nota concluida", status="done")
        # the open note was the last one touched
        Note.objects.filter(pk=self.open.pk).update(updated_at=timezone.now() + timedelta(minutes=5))

    def _titles(self, **params):
        response = self.client.get(reverse("notes:list"), params)
        self.assertEqual(response.status_code, 200)
        return [n.title for n in response.context["notes"]], response

    def test_the_most_recent_comes_first_whatever_its_status(self):
        titles, _ = self._titles()
        self.assertEqual(titles[0], "nota aberta nova")
        self.assertNotIn("nota concluida", titles)              # "Ativas" still leaves the finished ones out

    def test_todas_shows_every_note(self):
        titles, response = self._titles(status="all")
        self.assertIn("nota concluida", titles)
        self.assertEqual(response.context["paginator"].count, 33)

    def test_the_open_card(self):
        _, response = self._titles()
        self.assertEqual(response.context["waiting_count"], 1)
        self.assertContains(response, "?status=open")
        titles, _ = self._titles(status="open")
        self.assertEqual(titles, ["nota aberta nova"])

    def test_page_links_keep_the_filter(self):
        _, response = self._titles(status="authorized")
        self.assertContains(response, "?status=authorized&page=2")
        titles, _ = self._titles(status="authorized", page=2)
        self.assertEqual(len(titles), 1)

    def test_an_unknown_status_falls_back_to_the_active_ones(self):
        _, response = self._titles(status="xyz")
        self.assertEqual(response.context["status_filter"], "active")
