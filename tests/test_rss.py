import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import patch

from textual.widgets import DataTable, Input, Select

from tabi.crawler import GRANTS_ID, JOBS_ID, LIVE_FEEDS, CrawlError, source_trust
from tabi.discover import LIVE_SOURCES, Discover, listing_details
from tabi.network import RequestBudget
from tabi.rss import RSSCrawler, parse_feed, public_address, public_url, rss_id_prefix
from tabi.sources import Source, source_url
from tabi.state import save_state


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
            with patch("tabi.network.socket.getaddrinfo", return_value=[(0, 0, 0, "", (address, 443))]):
                with self.assertRaisesRegex(CrawlError, "public addresses"):
                    public_address("jobs.example", 443, RequestBudget(Event(), monotonic() + 2))

    def test_cached_listing_migration_and_pruning_preserve_tracking(self):
        source = Source(FEED_URL, "Jobs", FEED_URL, "JP", "JOB")
        item, = parse_feed(ATOM, source, FEED_URL)
        other = "https://more-jobs.example/feed"
        other_item, = parse_feed(ATOM, replace(source, id=other, url=other), other)
        self.assertNotEqual(item.id, other_item.id)
        old_id = f"{FEED_URL}:role-1"
        record = {"stage": "Preparing Docs", "note": "Main note", "extra_notes": ["Second note"],
                  "interview": "2030-01-01T10:00:00+00:00", "interview_reminder": 3}
        cached = asdict(replace(item, id=old_id))
        cached["title"] = chr(27) + item.title + chr(133)

        with TemporaryDirectory() as folder, patch("tabi.discover.UNTRACKED_CACHE_LIMIT", 1):
            path = Path(folder) / "user.json"
            save_state(path, {"bookmarks": [old_id], "tracked": {old_id: record}})
            save_state(path.with_name("listings.json"), {"listings": [
                cached, asdict(other_item), asdict(replace(other_item, id=rss_id_prefix(other) + "new"))]})
            app = Discover(path, live=True)
            self.assertEqual(app.tracked, {item.id: record})
            self.assertIn(item.id, app.bookmarks)
            self.assertIn(item.id, app.listings)
            self.assertEqual(app.listings[item.id].title, item.title)
            self.assertNotIn(other_item.id, app.listings)
            self.assertEqual(len(app.listings), 2)

            # Preferences may still contain the old ID after the normalized cache is saved.
            save_state(app.listing_path, {"listings": [asdict(listing) for listing in app.listings.values()]})
            self.assertEqual(Discover(path, live=True).tracked, {item.id: record})


class LiveFeedTest(unittest.IsolatedAsyncioTestCase):
    def test_built_in_feeds_keep_a_users_existing_copy(self):
        feeds = [source for key, source in LIVE_SOURCES.items() if key not in LIVE_FEEDS]
        self.assertTrue(feeds)
        for source in feeds:
            self.assertEqual((source.id, source_url(source.url)), (source.url, source.url))
            self.assertTrue(public_url(source.url))
        mine = replace(feeds[0], name="Mine", category="GRT", enabled=False)
        item, = parse_feed(ATOM, mine, mine.url)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "user.json"
            save_state(path.with_name("sources-live.json"), {"sources": [asdict(mine)], "catalog": list(LIVE_FEEDS)})
            save_state(path.with_name("listings.json"), {"listings": [asdict(item)]})
            app = Discover(path, live=True)
            self.assertEqual(app.sources[mine.id], mine)
            self.assertEqual(app.sources[feeds[1].id], feeds[1])
            self.assertFalse(app.listing_error)
            self.assertEqual(list(app.listings), [item.id])

    async def test_feeds_are_marked_unverified_and_hidden_by_the_official_filter(self):
        feed = Source(FEED_URL, "Jobs", FEED_URL, "GB", "GRT")
        item, = parse_feed(ATOM, feed, FEED_URL)
        grant = replace(item, id="grant", source_id=GRANTS_ID, url="https://www.find-government-grants.service.gov.uk/grants/a")
        self.assertEqual([source_trust(key) for key in (GRANTS_ID, JOBS_ID, FEED_URL, "manual", None)],
                         ["Official", "Job board", "Unverified", "Unverified", None])
        self.assertIn("Never pay to apply", listing_details(item, False).plain)
        self.assertNotIn("Never pay to apply", listing_details(grant, False).plain)
        with TemporaryDirectory() as folder:
            app = Discover(Path(folder) / "user.json", live=True)
            app.listings = {listing.id: listing for listing in (item, grant)}
            async with app.run_test(size=(132, 36)) as pilot:
                self.assertEqual(len(app.rows), 2)
                self.assertIn("Unverified", app.query_one("#listings", DataTable).get_row(item.id)[1].plain)
                await pilot.press("space", "down", "space", "v")
                columns = [str(column.content) for column in app.screen.query(".comparison-item")]
                self.assertEqual({trust for trust in ("Official", "Unverified") for text in columns
                                  if f"Source trust\n{trust}\n" in text}, {"Official", "Unverified"})
                await pilot.press("escape")
                await pilot.press("f")
                await pilot.pause()
                self.assertEqual([row.id for row in app.rows], ["grant"])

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
                key = rss_id_prefix(FEED_URL) + "role-1"
                self.assertEqual(app.listings[key].title, "Test role")
                app.change_source(FEED_URL, None, "Removed")
                self.assertIn(key, Discover(path, live=True).listings)

    async def test_external_listing_confirmation_and_public_host_check(self):
        source = Source(FEED_URL, "Jobs", FEED_URL, "JP", "JOB")
        item, = parse_feed(ATOM, source, FEED_URL)
        item = replace(item, url="https://employer.example/jobs/1")
        with TemporaryDirectory() as folder, patch("tabi.discover.open_browser") as browser:
            app = Discover(Path(folder) / "user.json", live=True)
            async with app.run_test(size=(132, 36)) as pilot:
                app.open_listing_url(item)
                await pilot.pause()
                self.assertIn("employer.example", app.screen.context)
                await pilot.press("enter")
                browser.assert_not_called()
                with patch("tabi.discover.public_address", side_effect=CrawlError("Blocked URL", "Private host")) as resolve:
                    app.open_listing_url(item)
                    await pilot.press("down", "enter")
                    await app.workers.wait_for_complete()
                    self.assertEqual(resolve.call_args.args[:2], ("employer.example", 443))
                    browser.assert_not_called()
                with patch("tabi.discover.public_address"):
                    app.open_listing_url(item)
                    await pilot.press("down", "enter")
                    await app.workers.wait_for_complete()
                    browser.assert_called_once_with(item.url)
