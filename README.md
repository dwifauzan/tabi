# Tabi

Tabi is a keyboard-first terminal app for finding jobs, scholarships, internships, and grants by destination. Browse live listings in **Discover**, manage crawlers and feeds in **Sources**, track progress in **Applications**, and export deadlines and interviews from **Agenda**.

## Quick start

Use CPython 3.14.

```sh
python3.14 -m venv .venv-tabi
.venv-tabi/bin/python -m pip install -r requirements.txt
.venv-tabi/bin/python -m tabi
```

Tabi opens in live mode. Press **c** to choose destinations and categories, **r** to refresh listings from the matching enabled sources, and **a** to track the selected opportunity. The refresh bar shows how many sources match and what the last run found. Use `--demo` to explore the interface offline.

## Screenshots

Captured from the running TUI in offline demo mode, with example tracking data.

**Discover**

![Tabi Discover showing destination filters, opportunity listings, and the selected listing's details](docs/screenshots/discover.png)

<details>
<summary>Applications, Agenda, and Sources</summary>

**Applications**

![Tabi Applications showing stage lanes, a document checklist, and personal notes](docs/screenshots/applications.png)

**Agenda**

![Tabi Agenda showing upcoming deadlines, an interview, and the selected deadline's reminder controls](docs/screenshots/agenda.png)

**Sources**

![Tabi Sources showing source health, run and retry controls, and crawl logs](docs/screenshots/sources.png)

</details>

## Discover shortcuts

Press `?` on any main screen to open its full shortcut list.

| Keys | Action |
| --- | --- |
| Arrows, `Enter`, `/` | Browse results, open details, and search |
| `c`, `r` | Edit targets or crawl the selected sources |
| `b`, `s` | Bookmark a listing or switch between All and Saved |
| `Space`, `v` | Select two listings and compare them |
| `a`, `Ctrl+S`, `u` | Edit a listing's stage and note, save the tracking form, or undo the last tracking change |
| `n` | Add a note to the selected listing. Saving a note for a new listing tracks it in Preparing Docs. |
| `1`–`4` | Switch between Discover, Applications, Agenda, and Sources |
| `x`, `l`, `f`, `p` | Toggle expired listings, show listings with a confirmed no-language-test requirement, show official sources only, or pause/resume the crawl |

## Live sources and offline demo

Discover keeps cached results visible during a refresh. If a source fails, use **View Sources** to see the error and retry. **Run all enabled** in Sources (`4`) includes enabled sources outside your Discover targets. Press `o` in Discover or in a listing’s details to open the original page. Live and demo targets are remembered separately.

Choose **New** in Discover to see listings first found since you last opened live mode. Listing details show the last date Tabi saw the listing. When a successful refresh omits a previously cached listing, Tabi marks it **Not seen in the latest refresh** and keeps it available. Check the original listing to confirm whether it is still open.

| Category | Destination | Live source and scope |
| --- | --- | --- |
| Jobs | Germany | [Arbeitnow public API](https://www.arbeitnow.com/blog/job-board-api). One recent results page, filtered to recognizable German locations. The provider asks commercial users to contact it. |
| Scholarships | United Kingdom | [Commonwealth Scholarship Commission](https://cscuk.fcdo.gov.uk/about-us/scholarships-and-fellowships/). Three official programme pages. Discover shows whether applications are open, closed, or need checking based on the available text. |
| Scholarships | Japan | [Study in Japan](https://www.studyinjapan.go.jp/en/planning/scholarships/mext-scholarships/). Official MEXT and JASSO programme links. Confirm opening dates with the relevant embassy or institution. |
| Jobs | Japan | [Japan Dev](https://japan-dev.com/). Jobs featured on the homepage, with employer, location, and original listing links. |
| Internships | Japan | [METI Japan Internship Program](https://internshipprogram.go.jp/english/). One programme entry with the applicant deadline and closed status when explicitly published. |
| Internships | Switzerland | [CERN Careers](https://careers.cern/jobs/?job-search=internship). Explicit short-term internship vacancies. |
| Scholarships | Indonesia | [INDBeasiswa](https://indbeasiswa.com/) and [Beasiswa.id](https://beasiswa.id/) RSS feeds. Recent posts, in Indonesian. |
| Jobs | Cambodia | [Cambodia Jobs](https://www.cambodiajobs.biz/) Atom feed. Recent job posts, with the deadline in the title. |
| Scholarships | Australia | [Scholars4Dev](https://www.scholars4dev.com/category/country/australia-scholarships/) RSS feed. May include closed programmes and a few outside Australia. |
| Grants | United Kingdom | [GOV.UK Find a grant](https://www.find-government-grants.service.gov.uk/grants). Up to three result pages under the [published terms and licence](https://www.find-government-grants.service.gov.uk/info/terms-and-conditions). |

Check the original listing for current availability, eligibility, and dates.

### Source trust

Tabi does not check whether a listing is genuine. Listing details and the Compare screen show who runs its source:

- **Official**: the organization publishes its own programmes (GOV.UK, Commonwealth Scholarship Commission, Study in Japan, METI, CERN).
- **Job board**: employers write the posts (Arbeitnow, Japan Dev).
- **Unverified**: RSS and Atom feeds, including the built-in ones, and opportunities you add yourself. These are also marked in the results list.

Before applying to an unverified listing, find it on the organization's own website and never pay to apply. Press `f` in Discover to show official sources only.

South Korea, Remote, and Vietnam are available as destinations but have no built-in live source yet. Add an RSS or Atom feed to get listings for them.

### Add an RSS or Atom source

1. Open **Sources** with `4` and press `a`. Choose **RSS / Atom feed**, enter the exact public feed URL, and pick a country and category.
2. Choose **Enable after adding** to queue the first fetch, or select the source and press `r` to fetch later.
3. Return to Discover with `1`. Use `c` to include the feed's country and category. Feed items use the assigned country and category, so choose a feed whose entries match both.

Use **Website** to restore a removed website with a built-in adapter. A regular job-board URL needs an adapter in `tabi/crawler.py`. RSS and Atom fetches use public standard-port HTTP(S), follow same-origin redirects, and import up to 100 items per run. Use a feed's final URL if it redirects to a different host.

RSS listing details show the destination hostname. Tabi asks for confirmation before opening a different host and checks that the destination resolves to public addresses before handing it to the browser.

In **Sources**, `/` searches, `Space` toggles the selected source, `r` runs it, and `R` runs every enabled source. Use `p` to pause or resume and `s` to stop after the current source. Press `e` for errors only, `f` to toggle log following, `y` to copy the visible log, or `o` to open the selected source. Press `d` to remove a source and `Ctrl+Z` to undo the last source edit. Removed sources restore disabled, and stored listings and notes are retained.

**Applications** shows tracked opportunities in Saved, Preparing Docs, Applied, and Interview / Result lanes. Track a listing in Discover with `a`, then press `2` to open the board. To track an opportunity you found elsewhere, choose **Add new** or press `a` on the board. Enter its title, URL, category, and country. The deadline and note are optional. The opportunity starts in Saved, and its deadline appears in Agenda.

Use `/` to search, `f` for deadlines in the next seven days, and `h`/`l` or Tab to move between lanes. Press `d` for details, `m` to move an application, `t` to set or change a deadline, `i` to set an interview date, or `x` to archive it (`v` shows archived entries). Use Space in the document checklist, `n` to add a note, `e` to edit the selected note, `Delete` to remove it, and `Ctrl+Z` to undo the last tracking change. The checklist shows requirements available from the listing and lets you add your own.

**Agenda** shows application deadlines and interview times from your tracked listings. Press `3` to open it, `f` to switch between upcoming and all events, `z` to set the display timezone (your computer's timezone by default), `u` to set a reminder, and `e` to export the visible events to an `.ics` file in the local Tabi directory. Press `a` to open the selected application or `o` for the original listing. Deadlines with no published closing time are shown and exported as dates. Reminders are shown when Tabi is opened and included in calendar exports for calendars that support imported alarms.

Run the headless tests with `.venv-tabi/bin/python -m unittest discover -s tests`.

## Development

Textual supplies the terminal UI and background workers. Website adapters in [`tabi/crawler.py`](tabi/crawler.py) use Beautiful Soup for HTML and Python’s JSON support for APIs. The [RSS and Atom adapter](tabi/rss.py) parses public feeds. Crawls run in the background and keep cached listings when a source fails.

To add a website adapter, check its terms and robots rules, register the permitted entry path in `LIVE_FEEDS`, and map the page or API fields into `Listing` records. Add parser tests using local fixtures before running a live check. See [agent.md](agent.md) before cross-module, dependency, or storage changes.

Original design references are in [Discover](design%20tui/discover%20-%20feature%20flows/), [Sources](design%20tui/sources%20-%20feature%20flows/), [Applications](design%20tui/application%20-%20feature%20flows/), and [Agenda](design%20tui/agenda%20-%20feature%20flows/).

## JSON storage

Tabi stores targets, bookmarks, and notes in `.tabi/user.json`, and source settings in `.tabi/sources.json` for demo mode or `.tabi/sources-live.json` for live mode. Successful live results are merged and saved in `.tabi/listings.json`. The cache keeps all bookmarked and tracked listings plus up to 2,000 other recently fetched listings within a 16 MiB budget for untracked listing data. Tabi replaces the files atomically and preserves unreadable files for recovery. Run one writable instance at a time. Demo crawl results and session logs live in memory.
