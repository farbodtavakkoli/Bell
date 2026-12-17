# Copyright 2026 Amazon.com, Inc. or its affiliates. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Constrained HTTP access for reference downloads and the inference client.

Downloads require HTTPS, including every redirect. Clients may additionally use
HTTP on loopback, but never follow redirects. Default TLS verification is retained.
"""
import functools
import ipaddress
import urllib.error
import urllib.parse
import urllib.request


def validate_http_url(url, *, allow_loopback_http=False):
    """Reject non-HTTP transports and ambiguous URLs before urllib sees them."""
    if not isinstance(url, str) or any(ord(c) <= 32 or ord(c) == 127 for c in url) or "\\" in url:
        raise ValueError("HTTP URL must be a string without whitespace, controls, or backslashes")
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname
    if not host or parts.username is not None or parts.password is not None:
        raise ValueError("HTTP URL must have a hostname and no embedded credentials")
    # Accessing .port validates malformed and out-of-range port numbers.
    if parts.port == 0:
        raise ValueError("HTTP URL port must be between 1 and 65535")
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and allow_loopback_http:
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if loopback:
            return
    raise ValueError("URL must use HTTPS; HTTP is allowed only for a loopback inference service")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_redirects):
        self.allow_redirects = allow_redirects

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.allow_redirects:
            raise urllib.error.HTTPError(req.full_url, code, "HTTP redirects are disabled", headers, fp)
        # Never downgrade to HTTP, even when the initial request permits loopback HTTP.
        validate_http_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@functools.lru_cache(maxsize=None)
def _opener(allow_redirects):
    """One opener per redirect policy, built once: build_opener() creates a TLS context (loads the CA store),
    which costs ~15 ms per call on a trn2 host. OpenerDirector.open is safe to share across threads."""
    return urllib.request.build_opener(_CheckedRedirects(allow_redirects))


def open_http(url_or_request, *, timeout, allow_loopback_http=False, allow_redirects=False):
    """Open a validated URL/Request; the caller must close the response."""
    url = url_or_request.full_url if isinstance(url_or_request, urllib.request.Request) else url_or_request
    validate_http_url(url, allow_loopback_http=allow_loopback_http)
    return _opener(bool(allow_redirects)).open(url_or_request, timeout=timeout)
