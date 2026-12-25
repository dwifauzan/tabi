import json
import re
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from threading import Event
from time import monotonic, time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    Request,
    build_opener,
)
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from .fixtures import Listing
from .network import REQUEST_SECONDS, RequestBudget


GRANTS_ORIGIN = "https://www.find-government-grants.service.gov.uk"
GRANTS_ID = "govuk-find-a-grant"
GRANTS_NAME = "GOV.UK Find a grant"
JOBS_ID = "arbeitnow-de"
SCHOLARSHIPS_ID = "commonwealth-scholarships"
INTERNSHIPS_ID = "cern-internships"
JAPAN_SCHOLARSHIPS_ID = "study-in-japan-scholarships"
JAPAN_DEV_ID = "japan-dev-jobs"
METI_ID = "meti-japan-internship"
USER_AGENT = "Tabi/0.1 (personal opportunity crawler)"
MAX_BYTES = 2 * 1024 * 1024
MONTHS = "January February March April May June July August September October November December".split()
# shortcut: fetch up to three result pages per run until broader coverage is needed.
MAX_PAGES = 3


@dataclass(frozen=True)
class LiveFeed:
    name: str
    country: str
    category: str
    origin: str
    entries: tuple[str, ...]
    listing_path: str
    content_type: str = "text/html"
    max_bytes: int = MAX_BYTES
    max_pages: int = MAX_PAGES
    trust: str = "Unverified"


LIVE_FEEDS = {
    GRANTS_ID: LiveFeed(
        GRANTS_NAME, "GB", "GRT", GRANTS_ORIGIN, ("/grants",), r"/grants/[\w-]+/?",
        trust="Official",
    ),
    JOBS_ID: LiveFeed(
        "Arbeitnow Germany",
        "DE",
        "JOB",
        "https://www.arbeitnow.com",
        ("/api/job-board-api",),
        r"/jobs/companies/[\w-]+/[\w-]+/?",
        "application/json",
        max_bytes=4 * 1024 * 1024,
        max_pages=1,
        trust="Job board",
    ),
    SCHOLARSHIPS_ID: LiveFeed(
        "Commonwealth Scholarship Commission",
        "GB",
        "SCH",
        "https://cscuk.fcdo.gov.uk",
        (
            "/scholarships/commonwealth-masters-scholarships/",
            "/scholarships/commonwealth-shared-scholarships-applications/",
            "/scholarships/commonwealth-phd-scholarships-for-least-developed-countries-and-vulnerable-states/",
        ),
        r"/scholarships/[\w-]+/?",
        trust="Official",
    ),
    INTERNSHIPS_ID: LiveFeed(
        "CERN Short-Term Internships",
        "CH",
        "INT",
        "https://careers.cern",
        ("/jobs/?job-search=internship",),
        r"/jobs/short-term-internship-[\w-]+/?",
        trust="Official",
    ),
    JAPAN_SCHOLARSHIPS_ID: LiveFeed(
        "Study in Japan",
        "JP",
        "SCH",
        "https://www.studyinjapan.go.jp",
        (
            "/en/planning/scholarships/mext-scholarships/",
            "/en/planning/scholarships/jasso-scholarships/",
        ),
        r"/en/planning/scholarships/(?:mext|jasso)-scholarships/?",
        trust="Official",
    ),
    JAPAN_DEV_ID: LiveFeed(
        "Japan Dev",
        "JP",
        "JOB",
        "https://japan-dev.com",
        ("/",),
        r"/jobs/[\w-]+/[\w-]+/?",
        trust="Job board",
    ),
    METI_ID: LiveFeed(
        "METI Japan Internship Program",
        "JP",
        "INT",
        "https://internshipprogram.go.jp",
        ("/english/",),
        r"/english/",
        trust="Official",
    ),
}


class CrawlError(Exception):
    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


class CrawlCancelled(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TimedHTTP(HTTPHandler):
    def __init__(self, budget: RequestBudget) -> None:
        super().__init__()
        self.budget = budget

    def connection(self, protocol, host, **kwargs):
        connection = protocol(host, **kwargs)
        connection._create_connection = self.budget.connect
        return connection

    def http_open(self, request):
        return self.do_open(
            lambda host, **kwargs: self.connection(HTTPConnection, host, **kwargs),
            request,
        )


class TimedHTTPS(HTTPSHandler):
    def __init__(self, http: TimedHTTP) -> None:
        super().__init__()
        self.http = http

    def https_open(self, request):
        return self.do_open(
            lambda host, **kwargs: self.http.connection(
                HTTPSConnection, host, **kwargs
            ),
            request,
            context=self._context,
        )


def source_trust(source_id: str | None) -> str | None:
    """Say who runs the source, not whether a listing is genuine. Demo listings have no source."""
    if source_id is None:
        return None
    return LIVE_FEEDS[source_id].trust if source_id in LIVE_FEEDS else "Unverified"


def listing_link(source_id: str | None, url: str, origin: str | None = None) -> bool:
    feed = LIVE_FEEDS.get(source_id)
    if (
        feed is None
        or not isinstance(url, str)
        or any(char.isspace() or ord(char) < 32 for char in url)
    ):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    base = urlsplit(origin or feed.origin)
    return (
        (parsed.scheme, parsed.netloc) == (base.scheme, base.netloc)
        and not parsed.query
        and not parsed.fragment
        and re.fullmatch(feed.listing_path, parsed.path, re.ASCII) is not None
    )


def parse_grants(
    document: bytes, origin: str = GRANTS_ORIGIN
) -> tuple[list[Listing], str | None]:
    soup = BeautifulSoup(document, "html.parser")
    results = soup.select_one("ul.grants_list")
    if results is None:
        raise CrawlError("Parsing error", "Could not find the grant results list")
    listings = []
    for card in results.find_all("li", recursive=False):
        link = card.select_one("h2 a[href]")
        if link is None:
            raise CrawlError("Parsing error", "A grant card has no listing link")
        title = link.get_text(" ", strip=True)
        url = urljoin(origin, link["href"])
        if not title or not listing_link(GRANTS_ID, url, origin):
            raise CrawlError(
                "Parsing error", "A grant card has an invalid title or destination"
            )
        fields = {}
        for term in card.select("dt"):
            value = term.find_next_sibling("dd")
            if value is not None:
                fields[term.get_text(" ", strip=True)] = value.get_text(" ", strip=True)
        location = fields.get("Location", "")
        if not location or all(
            place.strip() == "International" for place in location.split(",")
        ):
            continue
        deadline = None
        closing = fields.get("Closing date", "").split(",", 1)[0]
        if closing:
            try:
                day, month, year = closing.split()
                deadline = date(
                    int(year), MONTHS.index(month) + 1, int(day)
                ).isoformat()
            except ValueError:
                pass
        path = urlsplit(url).path.rstrip("/")
        listings.append(
            Listing(
                f"{GRANTS_ID}:{path}",
                "GRT",
                "GB",
                title,
                fields.get("Funding organisation", GRANTS_NAME),
                location,
                deadline,
                fields.get("How much you can get", "Check source"),
                "Check GOV.UK Find a grant for eligibility, application details, and the latest dates.",
                url=origin + path,
                source_id=GRANTS_ID,
            )
        )
    next_link = next(
        (
            a["href"]
            for a in soup.select("a.moj-pagination__link[href]")
            if a.get_text(" ", strip=True).casefold().startswith("next")
        ),
        None,
    )
    return listings, next_link


# shortcut: recognize common German location labels until the feed offers reliable country codes.
GERMAN_PLACES = frozenset(
    "aachen berlin bonn bremen dortmund dresden düsseldorf essen frankfurt freiburg "
    "hamburg hannover heidelberg karlsruhe köln cologne leipzig mannheim munich münchen "
    "nürnberg nuremberg potsdam regensburg stuttgart wiesbaden wolfsburg germany deutschland".split()
)


def parse_jobs(document: bytes) -> tuple[list[Listing], str | None]:
    payload = json.loads(document)
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise CrawlError("Parsing error", "Could not find the Arbeitnow results list")
    listings = []
    for row in payload["data"]:
        if not isinstance(row, dict):
            raise CrawlError("Parsing error", "Unexpected Arbeitnow record")
        location, title, company, url = (
            row.get(key) for key in ("location", "title", "company_name", "url")
        )
        if (
            not all(isinstance(value, str) for value in (location, title, company, url))
            or not title.strip()
        ):
            raise CrawlError(
                "Parsing error", "Arbeitnow record is missing required fields"
            )
        types = row.get("job_types") or []
        if not isinstance(types, list) or not all(
            isinstance(value, str) for value in types
        ):
            raise CrawlError("Parsing error", "Unexpected Arbeitnow job types")
        if (
            not GERMAN_PLACES.intersection(
                re.findall(r"[^\W\d_]+", location.casefold())
            )
            or re.search(
                r"\b(?:intern|internship|praktikum|praktikant\w*)\b",
                " ".join([title, *types]),
                re.I,
            )
            or not listing_link(JOBS_ID, url)
        ):
            continue
        listings.append(
            Listing(
                f"{JOBS_ID}:{urlsplit(url).path.rstrip('/')}",
                "JOB",
                "DE",
                title.strip(),
                company.strip() or "Check source",
                location.strip(),
                None,
                "Check source",
                "Check Arbeitnow for the role, work location, and application details.",
                url=url,
                source_id=JOBS_ID,
            )
        )
    links = payload.get("links")
    next_link = links.get("next") if isinstance(links, dict) else None
    if next_link is not None and not isinstance(next_link, str):
        raise CrawlError("Parsing error", "Unexpected Arbeitnow next page")
    return listings, next_link


def parse_scholarship(document: bytes, url: str) -> Listing:
    soup = BeautifulSoup(document, "html.parser")
    title = soup.select_one("h1")
    if title is None or "scholarship" not in title.get_text(" ", strip=True).casefold():
        raise CrawlError(
            "Parsing error", "Could not verify the Commonwealth scholarship page"
        )
    availability, deadline = "Check source", None
    for paragraph in soup.select("p"):
        text = " ".join(paragraph.stripped_strings)
        status = re.search(
            r"\bapplications\b[^.!?]{0,160}\bare\s+(?:now\s+closed\b|closed\b|now\s+open\b|open(?=[.!?]|$|\s+until\b))",
            text,
            re.I,
        )
        if status and availability != "Closed":
            availability = status[0].split()[-1].capitalize()
        if re.search(r"closing date|application deadline", text, re.I):
            match = re.search(
                r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")\s+(20\d{2})\b", text, re.I
            )
            if match:
                try:
                    deadline = date(
                        int(match[3]), MONTHS.index(match[2].title()) + 1, int(match[1])
                    ).isoformat()
                except ValueError:
                    pass
    if (
        availability == "Open"
        and deadline
        and date.fromisoformat(deadline) < date.today()
    ):
        availability = "Check source"
    return Listing(
        f"{SCHOLARSHIPS_ID}:{urlsplit(url).path.rstrip('/')}",
        "SCH",
        "GB",
        title.get_text(" ", strip=True),
        LIVE_FEEDS[SCHOLARSHIPS_ID].name,
        "United Kingdom",
        deadline,
        "Check source",
        "Check the Commission's official programme page for eligibility and the application window.",
        url=url,
        source_id=SCHOLARSHIPS_ID,
        availability=availability,
    )


def parse_japan_scholarship(document: bytes, url: str) -> Listing:
    path = urlsplit(url).path.rstrip("/")
    mext = path.endswith("/mext-scholarships")
    provider = "MEXT" if mext else "JASSO"
    headings = BeautifulSoup(document, "html.parser").select("h2")
    if not any(
        f"({provider.lower()}) scholarship"
        in heading.get_text(" ", strip=True).casefold()
        for heading in headings
    ):
        raise CrawlError(
            "Parsing error", f"Could not verify the {provider} scholarship page"
        )
    return Listing(
        f"{JAPAN_SCHOLARSHIPS_ID}:{path}",
        "SCH",
        "JP",
        "Japanese Government MEXT Scholarship"
        if mext
        else "JASSO Scholarships for International Students",
        provider,
        "Japan",
        None,
        "Check source",
        "See Study in Japan for programme details. Confirm application dates with the relevant embassy or institution.",
        url=url,
        source_id=JAPAN_SCHOLARSHIPS_ID,
        availability="Check source",
    )


def parse_japan_dev(document: bytes) -> list[Listing]:
    feed = LIVE_FEEDS[JAPAN_DEV_ID]
    soup = BeautifulSoup(document, "html.parser")
    cards = soup.select(".top-job-item")
    if not cards:
        raise CrawlError("Parsing error", "Could not find Japan Dev job cards")
    listings = []
    for card in cards:
        link = card.select_one("h3 a.top-job-item__title[href]")
        company = card.select_one(".job-logo__company-name")
        if (
            link is None
            or company is None
            or not link.get_text(strip=True)
            or not company.get_text(strip=True)
        ):
            raise CrawlError(
                "Parsing error", "Japan Dev job card is missing a title or employer"
            )
        url = urljoin(feed.origin, link["href"])
        if not listing_link(JAPAN_DEV_ID, url):
            raise CrawlError(
                "Parsing error",
                "Japan Dev job card points outside the approved listing scope",
            )
        location = card.select_one(".job-logo__location")
        listings.append(
            Listing(
                f"{JAPAN_DEV_ID}:{urlsplit(url).path.rstrip('/')}",
                "JOB",
                "JP",
                link.get_text(" ", strip=True),
                company.get_text(" ", strip=True),
                location.get_text(" ", strip=True) if location else "Japan",
                None,
                "Check source",
                "See Japan Dev for job details and applications.",
                url=url,
                source_id=JAPAN_DEV_ID,
            )
        )
    return listings


def parse_meti_internship(document: bytes) -> Listing:
    feed = LIVE_FEEDS[METI_ID]
    soup = BeautifulSoup(document, "html.parser")
    if (
        soup.title is None
        or "japan internship program"
        not in soup.title.get_text(" ", strip=True).casefold()
    ):
        raise CrawlError(
            "Parsing error", "Could not verify the METI internship programme page"
        )
    # Use the applicant notice. The company deadline can belong to a different round.
    note = soup.select_one(".btn_gray .top_link_btn_note")
    notice = " ".join(note.stripped_strings) if note else ""
    deadline = None
    status = "Check source"
    closed = re.search(
        r"^the application period closed on ([a-z]+) (\d{1,2}), (20\d{2})\b",
        notice,
        re.I,
    )
    if closed:
        status = "Closed"
        try:
            deadline = date(
                int(closed[3]), MONTHS.index(closed[1].title()) + 1, int(closed[2])
            ).isoformat()
        except ValueError:
            pass
    return Listing(
        METI_ID,
        "INT",
        "JP",
        feed.name,
        "METI",
        "Japan",
        deadline,
        "Check source",
        "See the official METI programme for applicant eligibility and the next application round.",
        url=feed.origin + feed.entries[0],
        source_id=METI_ID,
        availability=status,
    )


def parse_internships(document: bytes) -> list[Listing]:
    feed = LIVE_FEEDS[INTERNSHIPS_ID]
    soup = BeautifulSoup(document, "html.parser")
    cards = soup.select(".archive__term-jobs a.job-offer-teaser[href]")
    if not cards:
        raise CrawlError("Parsing error", "Could not find CERN vacancy cards")
    listings = []
    for card in cards:
        url = urljoin(feed.origin, card["href"])
        if not listing_link(INTERNSHIPS_ID, url):
            continue
        title = card.select_one("h3")
        if title is None or not title.get_text(strip=True):
            raise CrawlError("Parsing error", "CERN internship card is missing a title")
        contract = card.select_one(".contract-tag")
        listings.append(
            Listing(
                f"{INTERNSHIPS_ID}:{urlsplit(url).path.rstrip('/')}",
                "INT",
                "CH",
                title.get_text(" ", strip=True),
                "CERN",
                "Geneva, Switzerland",
                None,
                "Check source",
                "Check CERN Careers for eligibility, location, and the application deadline.",
                duration=contract.get_text(" ", strip=True)
                if contract
                else "Check source",
                url=url,
                source_id=INTERNSHIPS_ID,
            )
        )
    return listings


class SourceCrawler:
    def __init__(
        self,
        source_id: str = GRANTS_ID,
        *,
        origin: str | None = None,
        pace: float = 1.0,
    ) -> None:
        self.source_id = source_id
        self.feed = LIVE_FEEDS[source_id]
        self.origin = origin or self.feed.origin
        self.pace = pace
        self.next_request = 0.0
        self.retry_at = 0.0

    def fetch(
        self,
        url: str,
        content_types: tuple[str, ...],
        wait,
        cancel: Event,
        robots: RobotFileParser | None = None,
    ) -> bytes:
        base = urlsplit(self.origin)
        paths = (
            ("/robots.txt",)
            if robots is None
            else tuple(urlsplit(entry).path for entry in self.feed.entries)
        )
        wait(max(0.0, self.next_request - monotonic()))
        budget = RequestBudget(cancel, monotonic() + REQUEST_SECONDS)
        http = TimedHTTP(budget)
        opener = build_opener(NoRedirect(), http, TimedHTTPS(http))
        redirects = 0
        retried = False
        while redirects < 6:
            parsed = urlsplit(url)
            if (parsed.scheme, parsed.netloc) != (
                base.scheme,
                base.netloc,
            ) or parsed.path not in paths:
                raise CrawlError(
                    "Blocked URL", "Link or redirect outside the approved crawl scope"
                )
            if robots is not None and not robots.can_fetch(USER_AGENT, url):
                raise CrawlError("Robots denied", "robots.txt disallows this page")
            if redirects or retried:
                wait(max(0.0, self.next_request - monotonic()))
            if time() < self.retry_at:
                raise CrawlError(
                    "Rate limited", "Waiting for the server's Retry-After interval"
                )
            self.next_request = monotonic() + self.pace
            try:
                request = Request(
                    url,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Accept": ", ".join(content_types),
                    },
                )
                with (
                    budget,
                    opener.open(
                        request, timeout=min(8, budget.remaining())
                    ) as response,
                ):
                    budget.remaining()
                    if response.headers.get_content_type() not in content_types:
                        raise CrawlError(
                            "Unexpected content",
                            "Response type does not match the requested resource",
                        )
                    if (
                        response.headers.get("Content-Encoding", "identity").lower()
                        != "identity"
                    ):
                        raise CrawlError(
                            "Unexpected content", "Unsupported response encoding"
                        )
                    limit = MAX_BYTES if robots is None else self.feed.max_bytes
                    try:
                        return budget.read(response, limit)
                    except ValueError as error:
                        raise CrawlError("Response limit", str(error)) from error
            except HTTPError as error:
                with error:
                    if error.code in (301, 302, 303, 307, 308) and error.headers.get(
                        "Location"
                    ):
                        url = urljoin(url, error.headers["Location"])
                        redirects += 1
                        continue
                    if robots is None and error.code in (404, 410):
                        return b""
                    if error.code == 429 or (
                        error.code == 503 and error.headers.get("Retry-After")
                    ):
                        retry = error.headers.get("Retry-After", "60")
                        try:
                            if retry.isascii() and retry.isdecimal():
                                self.retry_at = time() + int(retry)
                            else:
                                self.retry_at = parsedate_to_datetime(retry).timestamp()
                        except (ValueError, OverflowError):
                            self.retry_at = time() + 60
                        raise CrawlError(
                            "Rate limited", f"HTTP {error.code}; cooldown applied"
                        ) from error
                    status = "Robots unavailable" if robots is None else "HTTP error"
                    raise CrawlError(status, f"HTTP {error.code}") from error
            except (OSError, HTTPException) as error:
                if cancel.is_set():
                    raise CrawlCancelled from error
                if monotonic() >= budget.expires:
                    raise CrawlError(
                        "Response limit", "Request exceeded its time limit"
                    ) from error
                cause = error.reason if isinstance(error, URLError) else error
                if (
                    self.source_id == GRANTS_ID
                    and not retried
                    and isinstance(cause, ConnectionResetError)
                ):
                    # Grants pagination can reset the connection between otherwise valid pages.
                    retried = True
                    continue
                status = "Robots unavailable" if robots is None else "Network error"
                raise CrawlError(status, f"Could not fetch {parsed.path}") from error
        raise CrawlError("Redirect limit", "Too many redirects")

    def crawl(self, cancel: Event, paused: Event) -> list[Listing]:
        def wait(seconds: float) -> None:
            if cancel.wait(seconds):
                raise CrawlCancelled
            while paused.is_set():
                if cancel.wait(0.1):
                    raise CrawlCancelled

        robots_url = self.origin + "/robots.txt"
        rules = RobotFileParser(robots_url)
        robots = self.fetch(robots_url, ("text/plain",), wait, cancel)
        rules.parse(robots.decode("utf-8", errors="replace").splitlines())
        results: dict[str, Listing] = {}
        seen = set()
        pending = [self.origin + entry for entry in self.feed.entries]
        while pending and len(seen) < self.feed.max_pages:
            url = pending.pop(0)
            seen.add(url)
            page = self.fetch(url, (self.feed.content_type,), wait, cancel, rules)
            next_link = None
            if self.source_id == GRANTS_ID:
                listings, next_link = parse_grants(page, self.origin)
            elif self.source_id == JOBS_ID:
                try:
                    listings, next_link = parse_jobs(page)
                except (json.JSONDecodeError, UnicodeError) as error:
                    raise CrawlError(
                        "Parsing error", "Could not decode the Arbeitnow response"
                    ) from error
            elif self.source_id == SCHOLARSHIPS_ID:
                listings = [parse_scholarship(page, url)]
            elif self.source_id == JAPAN_SCHOLARSHIPS_ID:
                listings = [parse_japan_scholarship(page, url)]
            elif self.source_id == JAPAN_DEV_ID:
                listings = parse_japan_dev(page)
            elif self.source_id == METI_ID:
                listings = [parse_meti_internship(page)]
            else:
                listings = parse_internships(page)
            results.update((listing.id, listing) for listing in listings)
            if next_link:
                next_url = urljoin(url, next_link)
                if next_url in seen:
                    raise CrawlError(
                        "Pagination error", "The next link repeats a visited page"
                    )
                pending.append(next_url)
        if cancel.is_set():
            raise CrawlCancelled
        return list(results.values())
