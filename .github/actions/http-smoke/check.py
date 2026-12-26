"""Check one production route without credentials, cookies or redirect following."""
import html
import json
import re
import sys
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoFollow(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def validate(url, kind, expected):
    if re.search(r"[\x00-\x20\x7f]", url):
        raise ValueError("invalid characters in URL")
    parsed = urlsplit(url)
    # Inputs are public routes, never signed or credential-bearing URLs.
    if (parsed.scheme != "https" or parsed.query or parsed.fragment or not parsed.hostname
            or parsed.hostname.endswith((".localhost", ".internal", ".local"))
            or parsed.netloc != parsed.hostname or not re.fullmatch(
                r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,63}", parsed.hostname)):
        raise ValueError("supply a public HTTPS hostname and path only")
    if kind not in {"title", "json", "access", "denied"} or not expected.strip():
        raise ValueError("expected a check mode and nonempty marker")
    if kind == "access" and not re.fullmatch(r"[a-z0-9-]+\.cloudflareaccess\.com", expected):
        raise ValueError("expected the Cloudflare Access team hostname")
    return parsed.hostname


def matches(kind, expected, host, status, content_type, location, body):
    if kind == "access":
        target = urlsplit(location)
        return (status == 302 and target.scheme == "https" and target.netloc == expected
                and target.path == f"/cdn-cgi/access/login/{host}")
    if kind == "denied":
        return status == 403 and content_type == "text/plain" and body.strip() == expected
    if status != 200:
        return False
    if kind == "json":
        if content_type != "application/json":
            return False
        data = json.loads(body)
        return isinstance(data, dict) and data.get("status") == expected
    if kind == "title" and content_type == "text/html":
        match = re.search(r"<title(?:\s[^>]*)?>(.*?)</title>", body, re.S | re.I)
        return bool(match and expected.casefold() in html.unescape(match[1]).casefold())
    return False


def probe(url):
    request = Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "DeploymentSmokeCheck/1.0"})
    try:
        response = build_opener(NoFollow()).open(request, timeout=8)
    except HTTPError as reply:
        response = reply  # Intentional Access redirects and client rejections.
    with response:
        return (response.status, response.headers.get_content_type(), response.headers.get("Location", ""),
                response.read(256 * 1024).decode("utf-8", "replace"))


def check(url, kind, expected, fetch=probe, pause=time.sleep):
    host = validate(url, kind, expected)
    for attempt in range(1, 7):
        try:
            response = fetch(url)
            if matches(kind, expected, host, *response):
                print(f"{host} passed {kind} on attempt {attempt}")
                return True
            reason = f"unexpected HTTP {response[0]} response"
        except (OSError, HTTPException, ValueError) as exc:
            reason = type(exc).__name__
        # Bodies and redirect targets can include private data or signed parameters.
        print(f"{host} attempt {attempt}/6: {reason}", flush=True)
        if attempt < 6:
            pause(5)
    return False


if __name__ == "__main__":
    import os
    try:
        ok = check(os.environ["LIVE_URL"], os.environ["LIVE_CHECK"], os.environ["LIVE_MARKER"])
    except ValueError:
        sys.exit("Invalid smoke check configuration")
    sys.exit(0 if ok else 1)
