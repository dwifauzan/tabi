# Tabi

Tabi is a terminal app for finding jobs, scholarships, internships, and grants by destination. **Discover** and **Sources** have an offline demo and a curated live catalog.

## Project setup

Use CPython 3.14, Textual, and Beautiful Soup. The existing `.venv` uses Python 3.9.6, so the setup below uses `.venv-tabi`.

```sh
python3.14 -m venv .venv-tabi
.venv-tabi/bin/python -m pip install -r requirements.txt
.venv-tabi/bin/python -m tabi
```

| Keys | Action |
| --- | --- |
| Arrows, `Enter`, `/` | Browse results, open details, and search |
| `c`, `r` | Edit targets or rerun the simulated crawl |
| `b`, `s` | Bookmark a listing or switch between All and Saved |
| `Space`, `v` | Select two listings and compare them |
| `a`, `Ctrl+S`, `u` | Edit a listing's stage and note, save the tracking form, or undo the last tracking change |
| `1`–`4` | Switch between Discover, Applications, Agenda, and Sources |
| `x`, `l`, `p` | Toggle expired listings, show listings with a confirmed no-language-test requirement, or pause/resume the crawl |

## Live sources and offline demo

```sh
.venv-tabi/bin/python -m tabi
```

Tabi opens in live mode and shows any cached results for your targets. Press `r` to fetch fresh listings, or press `4` to run a specific source or all enabled sources. Press `c` to change destinations and categories. Use `o` from Discover or a listing's details to open the original page. To launch with offline sample data, use `.venv-tabi/bin/python -m tabi --demo`. Live and demo targets are remembered separately.

| Category | Destination | Live source and scope |
| --- | --- | --- |
| Jobs | Germany | [Arbeitnow public API](https://www.arbeitnow.com/blog/job-board-api). One recent results page, filtered to recognizable German locations. The provider asks commercial users to contact it. |
| Scholarships | United Kingdom | [Commonwealth Scholarship Commission](https://cscuk.fcdo.gov.uk/about-us/scholarships-and-fellowships/). Three official programme pages. Discover shows whether applications are open, closed, or need checking based on the available text. |
| Scholarships | Japan | [Study in Japan](https://www.studyinjapan.go.jp/en/planning/scholarships/mext-scholarships/). Official MEXT and JASSO programme links. Confirm opening dates with the relevant embassy or institution. |
| Jobs | Japan | [Japan Dev](https://japan-dev.com/). Jobs featured on the homepage, with employer, location, and original listing links. |
| Internships | Japan | [METI Japan Internship Program](https://internshipprogram.go.jp/english/). One programme entry with the applicant deadline and closed status when explicitly published. |
| Internships | Switzerland | [CERN Careers](https://careers.cern/jobs/?job-search=internship). Explicit short-term internship vacancies. |
| Grants | United Kingdom | [GOV.UK Find a grant](https://www.find-government-grants.service.gov.uk/grants). Up to three result pages under the [published terms and licence](https://www.find-government-grants.service.gov.uk/info/terms-and-conditions). |

Check the original listing for current availability, eligibility, and dates.

### Add an RSS or Atom source

1. Open **Sources** with `4` and press `a`. Choose **RSS / Atom feed**, enter the exact public feed URL, and pick a country and category.
2. Choose **Enable after adding** to queue the first fetch, or select the source and press `r` to fetch later.
3. Return to Discover with `1`. Use `c` to include the feed's country and category. Feed items use the assigned country and category, so choose a feed whose entries match both.

Use **Website** to restore a removed website with a built-in adapter. A regular job-board URL needs an adapter in `tabi/crawler.py`. RSS and Atom fetches use public standard-port HTTP(S), follow same-origin redirects, and import up to 100 items per run. Use a feed's final URL if it redirects to a different host.

In **Sources**, `/` searches, `Space` toggles the selected source, `r` runs it, and `R` runs every enabled source. Use `p` to pause or resume and `s` to stop after the current source. Press `e` for errors only, `f` to toggle log following, `y` to copy the visible log, or `o` to open the selected source. Press `d` to remove a source and `Ctrl+Z` to undo the last source edit. Removed sources restore disabled, and stored listings and notes are retained.

**Applications** shows tracked live listings in Saved, Preparing Docs, Applied, and Interview / Result lanes. Track a listing in Discover with `a`, then press `2` to open the board. Use `/` to search, `f` for deadlines in the next seven days, and `h`/`l` or Tab to move between lanes. Press `m` to move an application, `i` to set an interview date, or `x` to archive it (`v` shows archived entries). Use Space in the document checklist, `n` to add a note, `e` to edit the selected note, `Delete` to remove it, and `Ctrl+Z` to undo the last tracking change. The checklist shows requirements available from the listing and lets you add your own.

**Agenda** shows application deadlines and interview times from your tracked listings. Press `3` to open it, `f` to switch between upcoming and all events, `z` to set the display timezone, `u` to set a reminder, and `e` to export the visible events to an `.ics` file in the local Tabi directory. Press `a` to open the selected application or `o` for the original listing. Deadlines with no published closing time are shown and exported as dates. Reminders are shown when Tabi is opened and included in calendar exports for calendars that support imported alarms.

Run the headless tests with `.venv-tabi/bin/python -m unittest discover -s tests`.

## Design folder inventory

| Folder | What the mockups show | Build order |
| --- | --- | --- |
| [Discover](design%20tui/discover%20-%20feature%20flows/) | Eight images covering live crawl, target selection and restart, instant search, comparison, and tracking with a note. | Build first. |
| [Sources](design%20tui/sources%20-%20feature%20flows/) | Eight images covering source health and logs, batch runs, RSS setup and validation, enable/disable, and removal with undo. | Offline manager implemented. |
| [Application](design%20tui/application%20-%20feature%20flows/) and [Agenda](design%20tui/agenda%20-%20feature%20flows/) | The four-stage application board, moving stages, document readiness, adding and removing notes, and the deadline agenda. | Both views use saved tracking data and source deadlines. |

## Python stack for the crawler milestone

| Responsibility | Library |
| --- | --- |
| Keyboard-driven TUI, panes, and dialogs | Textual provides a navigable results table, modal screens, and background worker integration. These match the Discover mockups with less custom UI code than `curses`. [Tables](https://textual.textualize.io/widgets/data_table/) · [Screens](https://textual.textualize.io/guide/screens/) · [Workers](https://textual.textualize.io/guide/workers/) |
| HTTP fetching, URL handling, and robots rules | `urllib.request`, `urllib.parse`, and `urllib.robotparser` ([Python docs](https://docs.python.org/3.14/library/urllib.html)) |
| Public feed and page extraction | Beautiful Soup with `html.parser` for HTML, `json` for APIs, and `xml.etree.ElementTree` for RSS and Atom. [Beautiful Soup docs](https://www.crummy.com/software/BeautifulSoup/bs4/doc/) |
| Background crawl and progress events | One Textual thread worker, with messages that carry a crawl run ID back to the app. |
| Cached listings, saved items, and target preferences | Local JSON files via `json`, `pathlib`, and `os.replace`. |
| Original listing links and offline tests | `webbrowser`, `unittest`, and Textual's headless test tools. [Textual testing](https://textual.textualize.io/guide/testing/) |

## JSON storage

Tabi stores targets, bookmarks, and notes in `.tabi/user.json`, and source settings in `.tabi/sources.json` for demo mode or `.tabi/sources-live.json` for live mode. Successful live results are merged and saved in `.tabi/listings.json`. Tabi replaces the files atomically and preserves unreadable files for recovery. Run one writable instance at a time. Demo crawl results and session logs live in memory.

## Live crawler implementation plan

**First delivery.** Run one verified static source for one destination and opportunity type. A user can start it from Discover or Sources, keep browsing during the run, and reopen its results after restarting Tabi. Keep the offline demo available for testing. Expand to a second country, then fill coverage across jobs, scholarships, internships, and grants as sources are verified.

1. **Verify the pilot source.** Pick a public source with useful listings in its returned HTML, a stable listing ID or URL, and terms and robots rules that permit the intended fetches. Record the allowed hosts, entry URL, destination, category, and how pagination works. Save small HTML fixtures for a normal page, an explicit empty page, and a changed layout. Prefer documented APIs and feeds when adding further sources. Country means the opportunity's destination, regardless of where its provider is based.
2. **Build the fetcher and scraper in `tabi/crawler.py`.** Use `urllib.request` for HTTP and a source-specific Beautiful Soup parser with `html.parser`. Extract title, organization, and original listing URL from known selectors. Read country and type from the listing when the source covers multiple destinations or categories. Use a source's declared defaults only when they apply to all its listings. Leave missing deadlines or funding unknown. Follow explicit pagination and detail links within the source's configured scope. Pace requests per host, use bounded request and response sizes, honor `Retry-After`, and validate every redirect before following it. Report robots denials, rate limits, timeouts, and selector failures separately. A missing listing container counts as a parser failure unless the page explicitly reports no listings. [Beautiful Soup selectors](https://www.crummy.com/software/BeautifulSoup/bs4/doc/#css-selectors) · [Python robots parser](https://docs.python.org/3.14/library/urllib.robotparser.html)
3. **Wire the worker into Discover and Sources.** Keep the current queue controls and run one source at a time in a Textual thread worker. Discover queues enabled sources matching selected countries and types, then filters the returned rows to those targets. Sources can run one enabled source or all enabled sources. Associate events with a crawl run ID so a target change can cancel the prior run between requests and drop late events. Pause prevents further requests after the in-flight request finishes. Stop after current lets the current source finish, then leaves the rest of the queue untouched by the crawler. Show per-source health, counts, and logs. [Textual workers](https://textual.textualize.io/guide/workers/)
4. **Persist live results and link to the original listing.** Add `.tabi/listings.json` and reuse the atomic writer in `tabi/state.py`. The app handles writes after a successful source batch. Deduplicate using the stable source ID plus the source listing ID, with a normalized listing URL as a fallback. Keep `.tabi/user.json` for bookmarks and notes, restore those references against the saved cache, and keep existing data when a source fails, is disabled, or is removed. A partial or failed run cannot erase cached results. Discover opens the validated original listing URL.
5. **Test before expanding coverage.** Test the parser against saved HTML and use a local HTTP fixture to cover pagination, timeouts, redirects, rate limits, and robots denials. Headless Textual tests should cover target changes, stale events, queue controls, failed-source retention, repeat-run deduplication, and restoration after a restart. The public RSS and Atom adapter validates addresses and redirects before fetching user-entered feed URLs.

The crawler and parsers live in `tabi/crawler.py`. Discover dispatches the live sources and writes the JSON cache. Sources displays run health and item counts. Follow `agent.md` for approval of future cross-module, dependency, or storage changes.

## Discover implementation order

1. **Build the screen with offline fixtures.** Use the live-crawl mockup as the layout reference. Put targets and filters on the left, the results list in the center, the selected listing on the right, and progress and shortcuts below. Include all four categories in the fixtures. Keep the results usable in a narrow terminal by opening details separately. Use arrow keys, `Tab`, `/` for search, `c` for targets, and `Esc` to leave a dialog.
2. **Make target selection drive the crawl.** Let users select one or more countries and opportunity types. Populate the picker from the source catalog and present Remote as a separate destination when supported. Show the actual number of enabled sources matching the selections. `Esc` discards edits. **Save & crawl** applies the targets, immediately shows matching cached results, and starts a new crawl. Honor **Remember on next launch**. If no sources match, explain the gap before starting any requests.
3. **Connect the first sources.** Verify and test a small catalog of public feeds, documented APIs, or permitted static pages across at least two countries. Aim for at least one source for each opportunity type and show users which combinations have coverage.
4. **Finish live browsing.** Store source, listing URL, title, organization, type, location, and optional deadline and funding or pay. Update matching records without duplicating them on repeat crawls, using a source listing ID or normalized URL. Preserve bookmarks and notes. Search titles, organizations, and descriptions as the user types. Keep row selection stable while results arrive, support the All and Saved views and **Hide expired**, and open the original listing from the details panel. Display missing fields as unknown and keep unknown deadlines visible under **Hide expired**.
5. **Discover interactions.** Compare two selected listings by funding or pay, deadline, timing, and required documents. Use **Track this opportunity** to save a stage, note, or checklist. The bookmark and tracked state are saved together.

## First milestone and checks

The first milestone is a keyboard-only flow from choosing countries and categories to opening a matching listing, with live results flowing into a searchable, persistent cache. Verify the crawl with local fixtures before trying live sources. Test that off-target and disabled sources are skipped, changing targets drops old-run events, repeat crawls avoid duplicates, a failed source keeps cached results, and remembered targets and bookmarks survive a restart. Manually check keyboard focus, dialog cancellation, terminal resizing, and updates during an active crawl.

The source URLs in the mockups are examples. Live country and category coverage depends on verifying real sources during implementation.
