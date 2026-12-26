"""Exercise all route contracts without contacting a deployed application."""
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import check


URL = "https://demo.example.com/"
TEAM = "test.cloudflareaccess.com"
DESTINATION = f"https://{TEAM}/cdn-cgi/access/login/demo.example.com?redirect=PRIVATE"


class SmokeTests(unittest.TestCase):
    def run_check(self, mode, expected, responses):
        stream = io.StringIO()
        fetch, pause = Mock(side_effect=responses), Mock()
        with redirect_stdout(stream):
            result = check.check(URL, mode, expected, fetch=fetch, pause=pause)
        self.assertNotIn("PRIVATE", stream.getvalue())
        self.assertEqual(pause.call_count, fetch.call_count - 1)
        return result

    def test_inputs(self):
        for value in ("http://demo.example.com", "https://127.0.0.1", "https://localhost",
                      "https://demo.local", "https://demo.internal", "https://user@demo.example.com",
                      "https://demo.example.com:82", URL + "?token=PRIVATE", URL + "#fragment",
                      URL + "\n"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                check.validate(value, "title", "Demo")
        for mode, marker in [("unknown", "ok"), ("title", " "), ("access", "redirect.example.com")]:
            with self.assertRaises(ValueError):
                check.validate(URL, mode, marker)

    def test_live_title(self):
        self.assertTrue(self.run_check("title", "A & B", [
            (200, "text/html", "", "<TITLE lang='en'>A &amp; B | Home</TITLE>")
        ]))
        for status, mime, body in [(500, "text/html", "<title>Demo</title>"),
                                   (200, "text/plain", "<title>Demo</title>"),
                                   (200, "text/html", "<title>Error</title>Demo PRIVATE")]:
            self.assertFalse(self.run_check("title", "Demo", [(status, mime, "", body)] * 6))

    def test_json_retries(self):
        self.assertTrue(self.run_check("json", "ok", [
            TimeoutError("PRIVATE"), (503, "text/plain", "", "PRIVATE"),
            (200, "application/json", "", "{PRIVATE"), (200, "application/json", "", "[]"),
            (200, "application/json", "", '{"status":"degraded"}'),
            (200, "application/json", "", '{"status":"ok"}'),
        ]))

    def test_private_routes(self):
        self.assertTrue(self.run_check("access", TEAM, [(302, "text/html", DESTINATION, "")]))
        for location in (DESTINATION.replace(TEAM, TEAM + ".example.com"),
                         DESTINATION.replace("demo.", "wrong."), DESTINATION.replace("https", "http")):
            self.assertFalse(self.run_check("access", TEAM, [(302, "text/html", location, "")] * 6))
        self.assertFalse(self.run_check("access", TEAM, [(200, "text/html", "", "PRIVATE")] * 6))

    def test_expected_client_rejection(self):
        self.assertTrue(self.run_check("denied", "Forbidden", [(403, "text/plain", "", "Forbidden\n")]))
        self.assertFalse(self.run_check("denied", "Forbidden", [
            (403, "text/plain", "", "Forbidden by another service PRIVATE")
        ] * 6))

    def test_redirect_handling(self):
        self.assertIsNone(check.NoFollow().redirect_request(None, None, 302, "", {}, DESTINATION))
        with patch("check.build_opener") as opener:
            from email.message import Message
            headers = Message()
            headers["Location"] = DESTINATION
            opener.return_value.open.side_effect = HTTPError(URL, 302, "", headers, io.BytesIO(b""))
            self.assertTrue(check.matches("access", TEAM, "demo.example.com", *check.probe(URL)))
            self.assertIsInstance(opener.call_args.args[0], check.NoFollow)
            opener.return_value.open.assert_called_once()


if __name__ == "__main__":
    unittest.main()
