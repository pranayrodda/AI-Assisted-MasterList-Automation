from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from typing import Callable


PARSER_VERSION = "html-text-v1"
MAX_REDIRECTS = 4
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_GLOBAL_RATE_LOCK = threading.Lock()
_GLOBAL_LAST_REQUEST: dict[str, float] = {}


class SourceFetchError(Exception):
    def __init__(self, category: str, http_status: int | None = None) -> None:
        super().__init__(category)
        self.category = category
        self.http_status = http_status


@dataclass(frozen=True)
class ValidatedSource:
    canonical_url: str
    hostname: str
    domain: str


@dataclass(frozen=True)
class HttpResult:
    status: int
    headers: dict[str, str]
    body: bytes
    final_url: str


@dataclass(frozen=True)
class FetchedPage:
    source: ValidatedSource
    http_status: int
    cleaned_text: str
    final_url: str
    raw_html: str


def _allowed_domains(configured_domains: str | tuple[str, ...] | list[str]) -> tuple[str, ...]:
    values = (
        configured_domains.split(",")
        if isinstance(configured_domains, str)
        else configured_domains
    )
    domains = []
    for value in values:
        domain = value.strip().rstrip(".").casefold()
        if not domain:
            continue
        try:
            domain = domain.encode("idna").decode("ascii")
        except UnicodeError:
            continue
        if "/" not in domain and ":" not in domain and "@" not in domain:
            domains.append(domain)
    return tuple(sorted(set(domains), key=len, reverse=True))


def validate_source_url(
    raw_url: str,
    configured_domains: str | tuple[str, ...] | list[str],
) -> ValidatedSource:
    try:
        parsed = urlsplit(raw_url.strip())
        hostname = parsed.hostname
        port = parsed.port
    except (ValueError, AttributeError):
        raise SourceFetchError("invalid_url") from None

    if (
        parsed.scheme.casefold() != "https"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        raise SourceFetchError("invalid_url")

    hostname = hostname.rstrip(".").casefold()
    try:
        hostname = hostname.encode("idna").decode("ascii")
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    except UnicodeError:
        raise SourceFetchError("invalid_url") from None
    else:
        raise SourceFetchError("blocked_host")

    domain = next(
        (
            candidate
            for candidate in _allowed_domains(configured_domains)
            if hostname == candidate or hostname.endswith(f".{candidate}")
        ),
        None,
    )
    if domain is None:
        raise SourceFetchError("domain_not_allowed")
    normalized_path = parsed.path.rstrip("/").casefold()
    if normalized_path in {
        "",
        "/home",
        "/homepage",
        "/index",
        "/index.html",
        "/us",
    } or re.fullmatch(r"/[a-z]{2}(?:-[a-z]{2})?", normalized_path):
        raise SourceFetchError("homepage_not_allowed")

    path = parsed.path or "/"
    if not path.startswith("/") or "\\" in path or "\x00" in path:
        raise SourceFetchError("invalid_url")
    canonical_url = urlunsplit(("https", hostname, path, "", ""))
    return ValidatedSource(canonical_url, hostname, domain)


def resolve_public_addresses(hostname: str, port: int = 443) -> list[str]:
    try:
        records = socket.getaddrinfo(
            hostname,
            port,
            type=socket.SOCK_STREAM,
        )
    except OSError:
        raise SourceFetchError("dns_failure") from None

    addresses = list(dict.fromkeys(record[4][0] for record in records))
    if not addresses:
        raise SourceFetchError("dns_failure")
    _validate_public_addresses(addresses)
    return addresses


def _validate_public_addresses(addresses: list[str]) -> None:
    if not addresses:
        raise SourceFetchError("dns_failure")
    for address in addresses:
        try:
            parsed_address = ipaddress.ip_address(address)
        except ValueError:
            raise SourceFetchError("dns_failure") from None
        if not parsed_address.is_global:
            raise SourceFetchError("blocked_host")


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        hostname: str,
        pinned_ip: str,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(hostname, 443, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        sock = socket.create_connection(
            (self._pinned_ip, 443),
            self.timeout,
            self.source_address,
        )
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


class _PageTextParser(HTMLParser):
    _IGNORED_ELEMENTS = {"script", "style", "noscript", "svg", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() in self._IGNORED_ELEMENTS:
            self._ignored_depth += 1
        elif tag.casefold() in {"p", "div", "li", "br", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() in self._IGNORED_ELEMENTS and self._ignored_depth:
            self._ignored_depth -= 1
        elif tag.casefold() in {"p", "div", "li", "br", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth:
            self.parts.append(data)


def clean_page_text(html: str) -> str:
    parser = _PageTextParser()
    parser.feed(html)
    parser.close()
    return "\n".join(
        line.strip()
        for line in "".join(parser.parts).splitlines()
        if line.strip()
    )


class OfficialSourceFetcher:
    def __init__(
        self,
        *,
        configured_domains: str,
        timeout_seconds: float,
        max_bytes: int,
        retry_attempts: int,
        rate_limit_seconds: float,
        user_agent: str,
        resolver: Callable[[str, int], list[str]] = resolve_public_addresses,
        request: Callable[[str, str, list[str]], HttpResult] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.configured_domains = configured_domains
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes
        self.retry_attempts = retry_attempts
        self.rate_limit_seconds = rate_limit_seconds
        self.user_agent = user_agent
        if (
            not user_agent
            or len(user_agent) > 200
            or any(ord(character) < 32 for character in user_agent)
        ):
            raise ValueError("Invalid source-fetch User-Agent configuration.")
        self.resolver = resolver
        self._request_override = request
        self.sleep = sleep
        self.clock = clock
        self._rate_lock = _GLOBAL_RATE_LOCK
        self._last_request = _GLOBAL_LAST_REQUEST
        self._robots_lock = threading.Lock()
        self._robots: dict[str, tuple[float, RobotFileParser]] = {}

    def _rate_limit(self, hostname: str) -> None:
        with self._rate_lock:
            now = self.clock()
            wait = self.rate_limit_seconds - (
                now - self._last_request.get(hostname, 0.0)
            )
            if wait > 0:
                self.sleep(wait)
            self._last_request[hostname] = self.clock()

    def _single_request(self, url: str) -> HttpResult:
        source = validate_source_url(url, self.configured_domains)
        addresses = self.resolver(source.hostname, 443)
        _validate_public_addresses(addresses)
        self._rate_limit(source.domain)
        if self._request_override:
            result = self._request_override(
                source.canonical_url,
                source.hostname,
                addresses,
            )
            if len(result.body) > self.max_bytes:
                raise SourceFetchError("response_too_large", result.status)
            return result

        connection = _PinnedHTTPSConnection(
            source.hostname,
            addresses[0],
            timeout=self.timeout_seconds,
            context=ssl.create_default_context(),
        )
        try:
            connection.request(
                "GET",
                urlsplit(source.canonical_url).path or "/",
                headers={
                    "Host": source.hostname,
                    "User-Agent": self.user_agent,
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )
            response = connection.getresponse()
            headers = {key.casefold(): value for key, value in response.getheaders()}
            body = bytearray()
            if response.status not in _REDIRECT_STATUSES:
                content_type = headers.get("content-type", "").split(";", 1)[0].strip().casefold()
                if "attachment" in headers.get("content-disposition", "").casefold():
                    raise SourceFetchError("attachment_response", response.status)
                if headers.get("content-encoding", "identity").casefold() not in {"", "identity"}:
                    raise SourceFetchError(
                        "unsupported_content_encoding",
                        response.status,
                    )
                is_robots_file = urlsplit(source.canonical_url).path == "/robots.txt"
                if content_type not in {
                    "text/html",
                    "application/xhtml+xml",
                    "text/plain",
                } or (content_type == "text/plain" and not is_robots_file):
                    return HttpResult(
                        response.status,
                        headers,
                        b"",
                        source.canonical_url,
                    )
                content_length = headers.get("content-length")
                if content_length:
                    try:
                        if int(content_length) > self.max_bytes:
                            raise SourceFetchError("response_too_large", response.status)
                    except ValueError:
                        raise SourceFetchError("invalid_response") from None
                while True:
                    chunk = response.read(min(8192, self.max_bytes + 1 - len(body)))
                    if not chunk:
                        break
                    body.extend(chunk)
                    if len(body) > self.max_bytes:
                        raise SourceFetchError("response_too_large", response.status)
            return HttpResult(response.status, headers, bytes(body), source.canonical_url)
        except SourceFetchError:
            raise
        except (OSError, http.client.HTTPException, ssl.SSLError, TimeoutError):
            raise SourceFetchError("network_error") from None
        finally:
            connection.close()

    def _request_with_redirects(
        self,
        url: str,
        *,
        check_robots: bool = False,
    ) -> HttpResult:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            source = validate_source_url(current, self.configured_domains)
            if check_robots and not self._robots_parser(source).can_fetch(
                self.user_agent,
                source.canonical_url,
            ):
                raise SourceFetchError("blocked_by_robots")
            result = self._single_request(source.canonical_url)
            if result.status not in _REDIRECT_STATUSES:
                return HttpResult(
                    result.status,
                    result.headers,
                    result.body,
                    source.canonical_url,
                )
            location = result.headers.get("location")
            if not location:
                raise SourceFetchError("invalid_redirect", result.status)
            current = urljoin(source.canonical_url, location)
            validate_source_url(current, self.configured_domains)
        raise SourceFetchError("too_many_redirects")

    def _request_with_retry(
        self,
        url: str,
        *,
        allow_not_found: bool = False,
        check_robots: bool = False,
    ) -> HttpResult:
        last_error: SourceFetchError | None = None
        for attempt in range(self.retry_attempts):
            try:
                result = self._request_with_redirects(
                    url,
                    check_robots=check_robots,
                )
                if result.status == 429 or 500 <= result.status <= 599:
                    last_error = SourceFetchError(
                        f"http_{result.status}",
                        result.status,
                    )
                elif result.status == 404 and allow_not_found:
                    return result
                elif result.status in {403, 404}:
                    raise SourceFetchError(f"http_{result.status}", result.status)
                elif result.status < 200 or result.status >= 300:
                    raise SourceFetchError(
                        f"http_{result.status}",
                        result.status,
                    )
                else:
                    return result
            except SourceFetchError as exc:
                if exc.category not in {
                    "network_error",
                    "dns_failure",
                    "http_429",
                }:
                    raise
                last_error = exc
            if attempt + 1 < self.retry_attempts:
                self.sleep(min(8.0, 0.5 * (2**attempt)))
        if last_error is not None:
            raise last_error
        raise SourceFetchError("network_error")

    def _robots_parser(self, source: ValidatedSource) -> RobotFileParser:
        cached = self._robots.get(source.hostname)
        if cached and cached[0] > self.clock():
            return cached[1]

        robots_url = f"https://{source.hostname}/robots.txt"
        try:
            result = self._request_with_retry(robots_url, allow_not_found=True)
        except SourceFetchError as exc:
            raise SourceFetchError(
                "robots_unavailable",
                exc.http_status,
            ) from None

        parser = RobotFileParser(robots_url)
        if result.status == 404:
            parser.parse([])
        elif result.status == 200:
            parser.parse(result.body.decode("utf-8", errors="replace").splitlines())
        else:
            raise SourceFetchError("robots_unavailable", result.status)
        with self._robots_lock:
            self._robots[source.hostname] = (self.clock() + 3600, parser)
        return parser

    def fetch_page(self, raw_url: str) -> FetchedPage:
        source = validate_source_url(raw_url, self.configured_domains)
        result = self._request_with_retry(
            source.canonical_url,
            check_robots=True,
        )
        content_type = result.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
        if content_type not in {"text/html", "application/xhtml+xml"}:
            raise SourceFetchError("non_html_response", result.status)
        charset = "utf-8"
        content_type_header = result.headers.get("content-type", "")
        for parameter in content_type_header.split(";")[1:]:
            key, separator, value = parameter.strip().partition("=")
            if separator and key.casefold() == "charset":
                charset = value.strip("\"' ")[:40] or "utf-8"
        try:
            html = result.body.decode(charset, errors="replace")
        except LookupError:
            html = result.body.decode("utf-8", errors="replace")
        return FetchedPage(
            source=source,
            http_status=result.status,
            cleaned_text=clean_page_text(html),
            final_url=result.final_url,
            raw_html=html,
        )

    def fetch(self, raw_url: str) -> tuple[ValidatedSource, int, str, str]:
        page = self.fetch_page(raw_url)
        return page.source, page.http_status, page.cleaned_text, page.final_url


__all__ = [
    "PARSER_VERSION",
    "FetchedPage",
    "HttpResult",
    "OfficialSourceFetcher",
    "SourceFetchError",
    "ValidatedSource",
    "clean_page_text",
    "resolve_public_addresses",
    "validate_source_url",
]
