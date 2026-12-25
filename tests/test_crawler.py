import json
import unittest
from dataclasses import asdict
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch

from tabi.crawler import (GRANTS_ID, GRANTS_ORIGIN, INTERNSHIPS_ID, JAPAN_DEV_ID, JAPAN_SCHOLARSHIPS_ID,
                          JOBS_ID, LIVE_FEEDS, METI_ID, SCHOLARSHIPS_ID, CrawlError, SourceCrawler, parse_grants,
                          parse_internships, parse_japan_dev, parse_jobs, parse_meti_internship, parse_scholarship)
from tabi.discover import LIVE_SOURCES, Discover
from tabi.rss import RSSCrawler
from tabi.sources import Source
from tabi.state import save_state


FIRST = b'''
<ul class="grants_list"><li><h2><a href="/grants/first">First grant</a></h2><dl>
<dt>Location</dt><dd>England</dd><dt>Closing date</dt><dd>20 January 2028, 11:59pm</dd>
</dl></li></ul><a class="moj-pagination__link" href="/grants?page=2">Next set of pages</a>
'''
SECOND = b'''
<ul class="grants_list"><li><h2><a href="/grants/second">Second grant</a></h2>
<dl><dt>Location</dt><dd>Scotland</dd></dl></li></ul>
'''
JAPAN_DEV_PAGE = b'''
<div class="top-job-item"><a class="job-logo__company-name">Example</a>
<h3><a class="top-job-item__title" href="/jobs/example/software-engineer">Software Engineer</a></h3>
<div class="job-logo__location">Tokyo</div></div>
'''
METI_PAGE = b'''
<title>METI Government of JAPAN Japan Internship Program</title>
<div class="companyBtn"><p class="top_link_btn_note">The application period closed on July 1, 2026.</p></div>
<div class="btn_gray"><p class="top_link_btn_note">The application period closed on June 30, 2026.</p></div>
'''


class FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.visited.append(self.path)
        if self.path == self.server.disconnect_path:
            self.server.disconnects -= 1
            if self.server.disconnects == 0:
                self.server.disconnect_path = None
            self.close_connection = True
            return
        if self.path == self.server.delayed_path:
            self.server.release_headers.wait(3)
        status, headers, body = self.server.routes[self.path]
        try:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *_args):
        pass


class CrawlerTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.close_server)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        self.server.visited = []
        self.server.delayed_path = None
        self.server.disconnect_path = None
        self.server.disconnects = 0
        self.server.release_headers = Event()
        self.server.routes = {
            "/robots.txt": (404, {}, b""),
            "/grants": (200, {"Content-Type": "text/html"}, FIRST),
            "/grants?page=2": (200, {"Content-Type": "text/html"}, SECOND),
        }
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.crawler = SourceCrawler(origin=f"http://127.0.0.1:{self.server.server_port}", pace=0)

    def close_server(self):
        self.server.release_headers.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def crawl(self):
        return self.crawler.crawl(Event(), Event())

    def test_parses_pages_and_optional_deadlines(self):
        listings = self.crawl()
        self.assertEqual([item.title for item in listings], ["First grant", "Second grant"])
        self.assertEqual([item.deadline for item in listings], ["2028-01-20", None])
        self.assertEqual(self.server.visited, ["/robots.txt", "/grants", "/grants?page=2"])
        with self.assertRaisesRegex(CrawlError, "results list"):
            parse_grants(b"<main>Unexpected layout</main>")

    def test_robots_and_redirect_scope(self):
        self.server.routes["/robots.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nDisallow: /grants")
        with self.assertRaisesRegex(CrawlError, "disallows"):
            self.crawl()
        self.assertEqual(self.server.visited, ["/robots.txt"])
        self.server.routes["/robots.txt"] = (404, {}, b"")
        self.server.routes["/grants"] = (302, {"Location": "/outside"}, b"")
        with self.assertRaisesRegex(CrawlError, "outside"):
            self.crawl()
        self.assertNotIn("/outside", self.server.visited)

    def test_honors_rate_limit_across_runs(self):
        self.server.routes["/grants"] = (429, {"Retry-After": "60"}, b"")
        with self.assertRaisesRegex(CrawlError, "cooldown"):
            self.crawl()
        with self.assertRaisesRegex(CrawlError, "Retry-After"):
            self.crawl()
        self.assertEqual(self.server.visited, ["/robots.txt", "/grants"])

    def test_grants_retries_a_dropped_page_once(self):
        page = "/grants?page=2"
        self.server.disconnect_path = page
        self.server.disconnects = 1
        self.assertEqual(len(self.crawl()), 2)
        self.assertEqual(self.server.visited, ["/robots.txt", "/grants", page, page])

        self.server.visited.clear()
        self.server.disconnect_path = page
        self.server.disconnects = 2
        with self.assertRaisesRegex(CrawlError, "Could not fetch"):
            self.crawl()
        self.assertEqual(self.server.visited, ["/robots.txt", "/grants", page, page])

    def test_deadline_includes_response_headers(self):
        self.server.delayed_path = "/robots.txt"
        with patch("tabi.crawler.REQUEST_SECONDS", 0.3):
            started = monotonic()
            with self.assertRaisesRegex(CrawlError, "time limit"):
                self.crawl()
            self.assertLess(monotonic() - started, 2)
        self.assertEqual(self.server.visited, ["/robots.txt"])

    def test_rss_fetch_reads_and_times_out_using_the_shared_transport(self):
        url = "http://jobs.example/feed"
        self.server.routes["/feed"] = (200, {"Content-Type": "application/rss+xml"}, b"<rss/>")
        crawler = RSSCrawler(Source(url, "Jobs", url, "JP", "JOB"))

        def connect(host, _port, **kwargs):
            return HTTPConnection(host, self.server.server_port, **kwargs)

        with (patch("tabi.rss.HTTPConnection", side_effect=connect),
              patch("tabi.rss.public_address", return_value="127.0.0.1"),
              patch("tabi.rss.REQUEST_SECONDS", 0.3)):
            self.assertEqual(crawler.fetch(url, lambda: None, Event()), (b"<rss/>", url))
            self.server.delayed_path = "/feed"
            with self.assertRaisesRegex(CrawlError, "time limit"):
                crawler.fetch(url, lambda: None, Event())

    def test_japan_scholarships_keep_application_status_unknown(self):
        feed = LIVE_FEEDS[JAPAN_SCHOLARSHIPS_ID]
        for path, provider in zip(feed.entries, ("MEXT", "JASSO"), strict=True):
            body = f"<h1>Scholarships</h1><h2>Official ({provider}) Scholarship</h2>".encode()
            self.server.routes[path] = (200, {"Content-Type": "text/html"}, body)
        crawler = SourceCrawler(JAPAN_SCHOLARSHIPS_ID, origin=self.crawler.origin, pace=0)
        entries = crawler.crawl(Event(), Event())
        self.assertEqual(self.server.visited, ["/robots.txt", *feed.entries])
        self.assertEqual([(item.country, item.category, item.organization, item.availability, item.deadline)
                          for item in entries], [("JP", "SCH", "MEXT", "Check source", None),
                                                ("JP", "SCH", "JASSO", "Check source", None)])


class LiveAppTest(unittest.IsolatedAsyncioTestCase):
    async def test_japan_job_and_internship_targets_dispatch_and_reload(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "user.json"
            app = Discover(path, live=True)
            job = parse_japan_dev(JAPAN_DEV_PAGE)[0]
            internship = parse_meti_internship(METI_PAGE)
            app.crawlers[JAPAN_DEV_ID].crawl = lambda *_: [job]
            app.crawlers[METI_ID].crawl = lambda *_: [internship]
            self.assertEqual((job.country, job.category, job.location), ("JP", "JOB", "Tokyo"))
            self.assertEqual((internship.country, internship.category), ("JP", "INT"))
            self.assertEqual((internship.availability, internship.deadline), ("Closed", "2026-06-30"))
            async with app.run_test() as pilot:
                app.apply_targets(({"JP"}, {"JOB", "INT"}, False))
                deadline = monotonic() + 2
                while app.crawl_queue and monotonic() < deadline:
                    await pilot.pause(0.02)
                self.assertEqual(app.source_health, {JAPAN_DEV_ID: "Live OK", METI_ID: "Live OK"})
                self.assertEqual(set(app.rows), {job, internship})
                self.assertEqual(Discover(path, live=True).listings, app.listings)

    async def test_target_change_discards_in_flight_batch(self):
        with TemporaryDirectory() as folder:
            app = Discover(Path(folder) / "user.json", live=True)
            app.countries, app.categories = {"GB"}, {"GRT"}
            listings, _ = parse_grants(SECOND)
            began, release = Event(), Event()

            def late_result(*_args):
                began.set()
                release.wait(3)
                return listings

            app.crawlers[GRANTS_ID].crawl = late_result
            async with app.run_test() as pilot:
                await pilot.press("r")
                self.assertTrue(began.is_set())
                app.apply_targets(({"KR"}, {"SCH"}, False))
                release.set()
                deadline = monotonic() + 2
                while app.live_active is not None and monotonic() < deadline:
                    await pilot.pause(0.02)
                self.assertIsNone(app.live_active)
                self.assertEqual(app.listings, {})
                self.assertFalse(app.listing_path.exists())

    async def test_live_cache_reloads_and_survives_failure(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "user.json"
            app = Discover(path, live=True)
            app.countries, app.categories = {"GB"}, {"GRT"}
            listings, _ = parse_grants(SECOND, GRANTS_ORIGIN)

            def fail(*_args):
                raise CrawlError("Parsing error", "Changed page")

            async with app.run_test(size=(100, 30)) as pilot:
                async def run():
                    await pilot.press("r")
                    deadline = monotonic() + 2
                    while app.live_active is not None and monotonic() < deadline:
                        await pilot.pause(0.02)
                    self.assertIsNone(app.live_active)

                app.crawlers[GRANTS_ID].crawl = lambda *_: listings
                await run()
                self.assertEqual(app.rows, listings)
                checked = app.source_last_success[GRANTS_ID]
                self.assertEqual(Discover(path, live=True).source_last_success[GRANTS_ID], checked)
                await pilot.press("b")
                await run()
                self.assertEqual(app.rows, listings)
                self.assertIn("Up to date", str(app.query_one("#crawl-progress").content))
                self.assertEqual(Discover(path, live=True).bookmarks, {listings[0].id})
                original_cache = app.listing_path.read_bytes()
                app.crawlers[GRANTS_ID].crawl = fail
                await run()
                self.assertEqual(app.source_health[GRANTS_ID], "Parsing error")
                self.assertIn("Showing saved results", str(app.query_one("#crawl-progress").content))
                self.assertTrue(app.query_one("#crawl-sources").display)
                self.assertEqual(app.listing_path.read_bytes(), original_cache)
                self.assertEqual(list(Discover(path, live=True).listings.values()), listings)

    async def test_new_filter_and_missing_listings_survive_relaunch(self):
        first = parse_grants(FIRST)[0][0]
        second = parse_grants(SECOND)[0][0]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "user.json"
            app = Discover(path, live=True)
            app.countries, app.categories = {"GB"}, {"GRT"}
            responses = iter([[first], [second]])
            app.crawlers[GRANTS_ID].crawl = lambda *_: next(responses)
            async with app.run_test(size=(100, 30)) as pilot:
                for _ in range(2):
                    app.action_crawl()
                    deadline = monotonic() + 2
                    while app.crawl_queue and monotonic() < deadline:
                        await pilot.pause(0.02)
                    self.assertFalse(app.crawl_queue)
                self.assertTrue(app.listings[first.id].not_seen)
                self.assertIsNotNone(app.listings[first.id].last_seen)
                self.assertFalse(app.listings[second.id].not_seen)
                self.assertTrue(await pilot.click("#new-view"))
                self.assertEqual({row.id for row in app.rows}, {first.id, second.id})

            next_visit = Discover(path, live=True)
            self.assertTrue(next_visit.listings[first.id].not_seen)
            async with next_visit.run_test():
                self.assertTrue(next_visit.is_new(next_visit.listings[second.id]))
            later_visit = Discover(path, live=True)
            self.assertFalse(later_visit.is_new(later_visit.listings[second.id]))

    async def test_upgrades_and_dispatches_multiple_sources(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "user.json"
            save_state(path.with_name("sources-live.json"), {"sources": [asdict(LIVE_SOURCES[GRANTS_ID])]})
            app = Discover(path, live=True)
            self.assertEqual(set(app.sources), set(LIVE_SOURCES))
            jobs, scholarship, internship = additional_listings()
            for listing in (jobs, scholarship, internship):
                app.crawlers[listing.source_id].crawl = lambda *_, listing=listing: [listing]
            app.countries, app.categories = {"DE", "GB", "CH"}, {"JOB", "SCH", "INT"}
            async with app.run_test() as pilot:
                await pilot.press("r")
                deadline = monotonic() + 2
                while app.crawl_queue and monotonic() < deadline:
                    await pilot.pause(0.02)
                self.assertEqual(app.crawl_queue, [])
                self.assertEqual(set(app.source_health), {JOBS_ID, SCHOLARSHIPS_ID, INTERNSHIPS_ID})
                self.assertEqual(set(Discover(path, live=True).listings), {jobs.id, scholarship.id, internship.id})
                app.change_source(JOBS_ID, None, "Removed")
                self.assertNotIn(JOBS_ID, Discover(path, live=True).sources)


def additional_listings():
    job = {"title": "Software engineer", "company_name": "Example", "location": "Berlin",
           "url": "https://www.arbeitnow.com/jobs/companies/example/engineer"}
    jobs, _ = parse_jobs(json.dumps({"data": [job, dict(job, location="London"), dict(job, title="Engineer intern"),
                                             dict(job, url="https://unrelated.example/engineer")]}).encode())
    scholarship_feed = LIVE_FEEDS[SCHOLARSHIPS_ID]
    scholarship = parse_scholarship(b"<h1>Commonwealth Scholarship</h1><p>Applications are now closed.</p>"
                                    b"<p>The closing date was 10 December 2026.</p>",
                                    scholarship_feed.origin + scholarship_feed.entries[0])
    internships = parse_internships(b'<ul class="archive__term-jobs"><li>'
                                    b'<a class="job-offer-teaser" href="/jobs/short-term-internship-2027-it/">'
                                    b'<h3>Short-Term Internship</h3></a>'
                                    b'<a class="job-offer-teaser" href="/jobs/full-time-role/"><h3>Other job</h3></a>'
                                    b'</li></ul>')
    assert len(jobs) == len(internships) == 1
    return jobs[0], scholarship, internships[0]


class NewParserTest(unittest.TestCase):
    def test_country_category_and_application_status(self):
        job, scholarship, internship = additional_listings()
        self.assertEqual((job.country, job.category), ("DE", "JOB"))
        self.assertEqual((scholarship.country, scholarship.category, scholarship.availability, scholarship.deadline),
                         ("GB", "SCH", "Closed", "2026-12-10"))
        self.assertEqual((internship.country, internship.category), ("CH", "INT"))
        pending = parse_scholarship(b"<h1>Commonwealth Scholarship</h1><p>Applications are open from March.</p>",
                                    scholarship.url)
        self.assertEqual(pending.availability, "Check source")
