import re
from functools import partial
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from ipaddress import ip_address
from time import monotonic
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

from .crawler import MAX_BYTES, USER_AGENT, CrawlCancelled, CrawlError
from .fixtures import COUNTRIES, Listing
from .network import REQUEST_SECONDS, RequestBudget


def unsafe_url_char(char: str) -> bool:
    code = ord(char)
    return char.isspace() or code < 32 or 127 <= code <= 159 or 0xD800 <= code <= 0xDFFF or char == "\\"


def public_url(url: str | None) -> bool:
    try:
        if not isinstance(url, str) or any(map(unsafe_url_char, url)):
            return False
        parts = urlsplit(url)
        host = parts.hostname
        if (parts.scheme not in ("http", "https") or not host or parts.username is not None
                or parts.port not in (None, 80 if parts.scheme == "http" else 443) or "%" in host):
            return False
        authority = f"[{host}]" if ":" in host else host
        if parts.netloc.lower() not in (authority, f"{authority}:{parts.port}"):
            return False
        try:
            ip_address(host)
        except ValueError:
            labels = host.rstrip(".").split(".")
            return (not host.endswith("..") and len(host) <= 254
                    and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
                    and re.fullmatch(r"[a-z](?:[a-z0-9-]*[a-z0-9])?", labels[-1]) is not None
                    and not re.fullmatch(r"0x[0-9a-f]*", labels[-1]))
        return True
    except ValueError:
        return False


def rss_listing_link(source_id: str | None, url: str) -> bool:
    return public_url(source_id) and public_url(url)


def public_address(host: str, port: int, budget: RequestBudget) -> str:
    addresses = [entry[4][0] for entry in budget.resolve(host, port)]
    for address in addresses:
        ip = ip_address(address)
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise CrawlError("Blocked URL", "Feed hosts must resolve only to public addresses")
    if not addresses:
        raise CrawlError("Network error", "Feed host has no addresses")
    return next((address for address in addresses if ":" not in address), addresses[0])


def rss_id_prefix(source_id: str) -> str:
    return f"rss:{len(source_id)}:{source_id}:"


def parse_feed(document: bytes, source, base: str) -> list[Listing]:
    # Reject XML entity declarations before passing untrusted data to ElementTree.
    if b"\x00" in document or re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", document, re.I):
        raise CrawlError("Invalid feed", "Feed contains unsupported XML declarations")
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as error:
        raise CrawlError("Invalid feed", "Expected an RSS or Atom feed URL") from error
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    if root.tag == "rss" and root.find("channel") is not None:
        entries = root.findall("channel/item")
    elif root.tag == "feed":
        entries = root.findall("entry")
    else:
        raise CrawlError("Invalid feed", "Expected an RSS or Atom feed URL")
    listings = []
    # shortcut: import the first 100 items until feeds need paging or backfill.
    for entry in entries[:100]:
        title = " ".join(entry.findtext("title", "").split())
        target = next((link.get("href") or (link.text or "").strip() for link in entry.findall("link")
                       if link.get("rel", "alternate") == "alternate"), "")
        if any(map(unsafe_url_char, target)):
            continue
        try:
            url = urljoin(base, target)
        except ValueError:
            continue
        if title and target and rss_listing_link(source.id, url):
            identity = (entry.findtext("guid") or entry.findtext("id") or url).strip() or url
            listings.append(Listing(rss_id_prefix(source.id) + identity, source.category, source.country, title,
                                    source.name, COUNTRIES[source.country], None, "Check source",
                                    "See the original listing for details and deadlines.", url=url, source_id=source.id))
    return list({listing.id: listing for listing in listings}.values())


class RSSCrawler:
    def __init__(self, source) -> None:
        self.source = source
        self.retry_at = 0.0

    def fetch(self, url: str, wait, cancel, *, robots=None) -> tuple[bytes, str]:
        wait()
        budget = RequestBudget(cancel, monotonic() + REQUEST_SECONDS)
        for _ in range(6):
            if not public_url(url):
                raise CrawlError("Blocked URL", "Expected a public HTTP or HTTPS URL on its standard port")
            if robots is not None and not robots.can_fetch(USER_AGENT, url):
                raise CrawlError("Robots denied", "robots.txt disallows the feed URL")
            parts = urlsplit(url)
            protocol = HTTPSConnection if parts.scheme == "https" else HTTPConnection
            port = 443 if parts.scheme == "https" else 80
            connection = None
            try:
                address = public_address(parts.hostname, port, budget)
                connection = protocol(parts.hostname, port, timeout=min(8, budget.remaining()))
                connection._create_connection = partial(budget.connect, address=address)
                with budget:
                    path = parts.path or "/"
                    if parts.query:
                        path += "?" + parts.query
                    connection.request("GET", path, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
                    with connection.getresponse() as response:
                        budget.remaining()
                        if response.status in (301, 302, 303, 307, 308) and (location := response.getheader("Location")):
                            redirected = urlsplit(urljoin(url, location))
                            if (redirected.scheme, redirected.netloc) != (parts.scheme, parts.netloc):
                                raise CrawlError("Redirect blocked", "Add the feed’s final URL directly")
                            url = redirected.geturl()
                            wait()
                            continue
                        if robots is None and response.status in (404, 410):
                            return b"", url
                        if response.status == 429:
                            retry = response.getheader("Retry-After", "")
                            delay = int(retry) if retry.isascii() and retry.isdigit() and len(retry) < 10 else 300
                            self.retry_at = monotonic() + delay
                            raise CrawlError("Rate limited", "Feed server requested a cooldown")
                        if response.status != 200:
                            raise CrawlError("HTTP error", f"HTTP {response.status}")
                        if response.getheader("Content-Encoding", "identity").lower() != "identity":
                            raise CrawlError("Invalid feed", "Unsupported response encoding")
                        try:
                            return budget.read(response, MAX_BYTES), url
                        except ValueError as error:
                            raise CrawlError("Response limit", str(error)) from error
            except (OSError, HTTPException) as error:
                if cancel.is_set():
                    raise CrawlCancelled from error
                if monotonic() >= budget.expires:
                    raise CrawlError("Response limit", "Request exceeded its time limit") from error
                raise CrawlError("Network error", "Could not fetch the feed or robots.txt") from error
            finally:
                if connection is not None:
                    connection.close()
        raise CrawlError("Redirect limit", "Too many redirects")

    def crawl(self, cancel, paused) -> list[Listing]:
        def wait() -> None:
            if cancel.wait(1):
                raise CrawlCancelled
            while paused.is_set():
                if cancel.wait(0.1):
                    raise CrawlCancelled

        if monotonic() < self.retry_at:
            raise CrawlError("Rate limited", "Feed server cooldown is still active")
        if not public_url(self.source.url):
            raise CrawlError("Blocked URL", "Expected a public HTTP or HTTPS feed URL")
        parts = urlsplit(self.source.url)
        robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
        rules = RobotFileParser(robots_url)
        data, _ = self.fetch(robots_url, wait, cancel)
        rules.parse(data.decode("utf-8", errors="replace").splitlines())
        document, final_url = self.fetch(self.source.url, wait, cancel, robots=rules)
        return parse_feed(document, self.source, final_url)
