import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from textual.widgets import Input, Select

from tabi.crawler import CrawlError
from tabi.discover import Discover
from tabi.rss import RSSCrawler, parse_feed, public_address
from tabi.sources import Source


FEED_URL = "https://jobs.example/feed.xml"
ATOM = b"""<feed xmlns='http://www.w3.org/2005/Atom'>
<entry><id>role-1</id><title>Test role</title><link href='/jobs/1'/></entry>
<entry><id>role-2</id><title>Invalid link</title><link href='file:///tmp/private'/></entry>
</feed>"""


class FeedTest(unittest.TestCase):
    def test_feed_shapes_and_private_network(self):
        source = Source(FEED_URL, "Jobs", FEED_URL, "JP", "JOB")
        item, = parse_feed(ATOM, source, FEED_URL)
        self.assertEqual((item.country, item.category, item.url), ("JP", "JOB", "https://jobs.example/jobs/1"))
        rss = b"<rss><channel><item><title>A job</title><link>/jobs/2</link></item></channel></rss>"
        self.assertEqual(parse_feed(rss, source, FEED_URL)[0].title, "A job")
        for body in (b"<html>Website</html>", b"<!DOCTYPE feed [<!ENTITY x 'hello'>]><feed/>"):
            with self.assertRaises(CrawlError):
                parse_feed(body, source, FEED_URL)
        for address in ("127.0.0.1", "169.254.169.254", "192.168.1.1", "::1", "::ffff:127.0.0.1"):
            with patch("tabi.rss.socket.getaddrinfo", return_value=[(0, 0, 0, "", (address, 443))]):
                with self.assertRaisesRegex(CrawlError, "public addresses"):
                    public_address("jobs.example", 443)


class LiveFeedTest(unittest.IsolatedAsyncioTestCase):
    async def test_add_feed_runs_and_keeps_listing_after_removal(self):
        def crawl(crawler, *_):
            return parse_feed(ATOM, crawler.source, FEED_URL)

        with TemporaryDirectory() as folder, patch.object(RSSCrawler, "crawl", crawl):
            path = Path(folder) / "user.json"
            app = Discover(path, live=True)
            async with app.run_test(size=(132, 36)) as pilot:
                await pilot.press("4", "a")
                app.screen.query_one("#feed-country", Select).value = "JP"
                app.screen.query_one("#feed-category", Select).value = "JOB"
                app.screen.query_one("#feed-url", Input).value = FEED_URL
                await pilot.press("enter")
                deadline = monotonic() + 2
                while app.crawl_queue and monotonic() < deadline:
                    await pilot.pause(0.02)
                self.assertEqual(app.source_health[FEED_URL], "Live OK")
                self.assertEqual(app.listings[f"{FEED_URL}:role-1"].title, "Test role")
                app.change_source(FEED_URL, None, "Removed")
                self.assertIn(f"{FEED_URL}:role-1", Discover(path, live=True).listings)
