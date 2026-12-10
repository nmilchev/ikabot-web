"""N-322: notices reach HTMX responses right away; list buttons on notes stay on the list."""
import json

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.middleware import SessionMiddleware

from core.middleware import HtmxMessagesMiddleware


def _request(htmx=True):
    request = RequestFactory().get("/", HTTP_HX_REQUEST="true" if htmx else "false")
    SessionMiddleware(lambda r: None).process_request(request)
    request._messages = FallbackStorage(request)
    return request


class HtmxMessagesTests(TestCase):
    def test_unread_notices_go_in_hx_trigger(self):
        request = _request()
        messages.success(request, "Nota criada.")
        response = HtmxMessagesMiddleware(lambda r: HttpResponse("ok", headers={"HX-Trigger": "refresh"}))(request)
        triggers = json.loads(response["HX-Trigger"])
        self.assertEqual(triggers["hubMessages"]["items"], [{"type": "success", "message": "Nota criada."}])
        self.assertTrue(triggers["refresh"])

    def test_a_redirect_or_a_full_page_keeps_them_for_the_bridge(self):
        request = _request()
        messages.info(request, "x")
        response = HtmxMessagesMiddleware(lambda r: HttpResponse(status=302))(request)
        self.assertFalse(response.has_header("HX-Trigger"))
        request = _request(htmx=False)
        messages.info(request, "x")
        self.assertFalse(HtmxMessagesMiddleware(lambda r: HttpResponse("ok"))(request).has_header("HX-Trigger"))

    def test_notices_the_page_already_showed_are_not_repeated(self):
        request = _request()
        messages.info(request, "x")
        list(request._messages)
        self.assertFalse(HtmxMessagesMiddleware(lambda r: HttpResponse("ok"))(request).has_header("HX-Trigger"))


class NoteListButtonTests(TestCase):
    def test_done_from_the_list_goes_back_to_the_list(self):
        from apps.notes.models import Note

        user = get_user_model().objects.create_superuser("n322", "n322@example.com", "x")
        self.client.force_login(user)
        note = Note.objects.create(title="t", body="b")
        response = self.client.post(_done_url(note), {"next": "/notes/?status=open"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/notes/?status=open")
        response = self.client.post(_done_url(note), {"next": "https://evil.example.com/"})
        self.assertNotIn("evil", response["Location"])


def _done_url(note):
    from django.urls import reverse
    return reverse("notes:done", args=[note.pk])
