"""Players' pictures from other sites reach the manual control only through the session's proxy (Rodrigo, 19/12)."""
from unittest.mock import MagicMock, patch

from apps.proxy.models import ProxyProfile

from . import outside_images
from .tests import GatewayTests


class OutsidePictureTests(GatewayTests):
    PAGE = (b'<html><body><img src="https://i.example.org/diretoria.png">'
            b'<img src="https://counter.example.net/c.php?c=1"><img src="https://gf1.geo.gfsrv.net/x.png"></body></html>')

    def _picture_url(self, html):
        start = html.index('src="/__ikabot/img?')
        return html[start + 5:html.index('"', start + 5)].replace("&amp;", "&")

    def _with_proxy(self):
        proxy = ProxyProfile._base_manager.create(address="198.51.100.7", port=8080, active=True)
        type(self.session).objects.filter(pk=self.session.pk).update(proxy_label=f"P{proxy.pk}", proxy_scope="account")
        return proxy

    def test_outside_pictures_point_at_the_session_and_the_game_cdn_stays(self):
        self._enter()
        self._game(self.PAGE)
        html = self.client.get("/index.php", HTTP_HOST=self.host).content.decode()
        self.assertNotIn("i.example.org", html)
        self.assertNotIn("counter.example.net", html)
        self.assertEqual(html.count('src="/__ikabot/img?'), 2)
        self.assertIn("https://gf1.geo.gfsrv.net/x.png", html)

    def test_the_game_ajax_answer_is_rewritten_too(self):
        self._enter()
        body = b'[["changeView",["allyPage","<img src=\\"https:\\/\\/i.example.org\\/a.png\\">"]]]'
        self._game(body, headers={"content-type": "text/html; charset=utf-8"})
        text = self.client.get("/index.php", HTTP_HOST=self.host).content.decode()
        self.assertNotIn("i.example.org", text)
        self.assertIn('\\/__ikabot\\/img?u=', text)

    def test_the_picture_comes_through_the_session_proxy(self):
        self._enter()
        proxy = self._with_proxy()
        self._game(self.PAGE)
        url = self._picture_url(self.client.get("/index.php", HTTP_HOST=self.host).content.decode())
        answer = MagicMock(status_code=200, url="https://i.example.org/diretoria.png", headers={"Content-Type": "image/png"})
        answer.iter_content.return_value = [b"\x89PNG..."]
        answer.__enter__.return_value = answer
        with patch("requests.get", return_value=answer) as fetch:
            got = self.client.get(url, HTTP_HOST=self.host)
        self.assertEqual((got.status_code, got["Content-Type"]), (200, "image/png"))
        self.assertEqual(fetch.call_args.kwargs["proxies"]["https"], proxy.proxy_url)
        self.assertNotIn("Cookie", fetch.call_args.kwargs["headers"])

    def test_without_a_proxy_nothing_is_fetched(self):
        self._enter()
        self._game(self.PAGE)
        url = self._picture_url(self.client.get("/index.php", HTTP_HOST=self.host).content.decode())
        with patch("requests.get") as fetch:
            self.assertEqual(self.client.get(url, HTTP_HOST=self.host).status_code, 404)
        fetch.assert_not_called()

    def test_a_forged_or_private_address_is_refused(self):
        self._enter()
        self._with_proxy()
        forged = f"/__ikabot/img?u={outside_images._token('http://127.0.0.1/x.png')}&s=0"
        signed_private = (f"/__ikabot/img?u={outside_images._token('http://10.0.0.1/x.png')}"
                          f"&s={outside_images._sign(self.session, 'http://10.0.0.1/x.png')}")
        with patch("requests.get") as fetch:
            self.assertEqual(self.client.get(forged, HTTP_HOST=self.host).status_code, 403)
            self.assertEqual(self.client.get(signed_private, HTTP_HOST=self.host).status_code, 403)
        fetch.assert_not_called()

    def test_an_svg_or_a_page_is_not_served(self):
        self._enter()
        self._with_proxy()
        self._game(self.PAGE)
        url = self._picture_url(self.client.get("/index.php", HTTP_HOST=self.host).content.decode())
        answer = MagicMock(status_code=200, url="https://i.example.org/diretoria.png", headers={"Content-Type": "image/svg+xml"})
        answer.__enter__.return_value = answer
        with patch("requests.get", return_value=answer):
            self.assertEqual(self.client.get(url, HTTP_HOST=self.host).status_code, 404)

    def test_another_browser_cannot_use_it(self):
        self._game(self.PAGE)
        url = f"/__ikabot/img?u={outside_images._token('https://i.example.org/a.png')}&s={outside_images._sign(self.session, 'https://i.example.org/a.png')}"
        self.assertEqual(self.client.get(url, HTTP_HOST=self.host).status_code, 403)
