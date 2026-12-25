from dataclasses import dataclass, field


COUNTRIES = {"JP": "Japan", "KR": "South Korea", "DE": "Germany", "Remote": "Remote",
             "GB": "United Kingdom", "CH": "Switzerland", "ID": "Indonesia", "KH": "Cambodia",
             "VN": "Vietnam", "AU": "Australia"}
CATEGORIES = {"JOB": "Jobs", "SCH": "Scholarships", "INT": "Internships", "GRT": "Grants"}

# Rich treats markup and terminal control characters separately. Keep ordinary line breaks in descriptions.
_DISPLAY_CONTROLS = dict.fromkeys([*range(32), *range(127, 160), *range(0xD800, 0xE000)])
del _DISPLAY_CONTROLS[10]


@dataclass(frozen=True)
class Listing:
    id: str
    category: str
    country: str
    title: str
    organization: str
    location: str
    deadline: str | None
    compensation: str
    description: str
    duration: str = "Check source"
    documents: str = "Check source"
    url: str | None = None
    source_id: str | None = None
    availability: str | None = None
    language_test_required: bool | None = None
    first_seen: str | None = field(default=None, compare=False)
    last_seen: str | None = field(default=None, compare=False)
    not_seen: bool = field(default=False, compare=False)

    def __post_init__(self) -> None:
        for field in ("title", "organization", "location", "compensation", "description", "duration", "documents"):
            value = getattr(self, field)
            if isinstance(value, str):
                clean = value.translate(_DISPLAY_CONTROLS)
                if field != "description":
                    clean = clean.replace("\n", " ")
                if clean != value:
                    object.__setattr__(self, field, clean)


LISTINGS = (
    Listing("hikari", "SCH", "JP", "Hikari Global Research Fellowship", "Hikari Research Foundation",
            "Kyoto, Japan", "2027-01-15", "¥145,000 / month + full tuition",
            "A two-year research fellowship for international graduates. Includes round-trip airfare. "
            "Applicants prepare a research plan, transcripts, and two references.",
            "24 months / Oct 2027", "CV, transcripts, research plan, two references"),
    Listing("koyo-job", "JOB", "JP", "Frontend Engineer", "Koyo Studio",
            "Tokyo, Japan", "2027-01-20", "¥6–9M / year",
            "Build accessible interfaces for an international product team."),
    Listing("mirae", "INT", "KR", "Robotics Research Intern", "Mirae Labs",
            "Seoul, South Korea", "2027-01-22", "₩2.4M / month",
            "Support robotics experiments and document results with the applied research team."),
    Listing("rhein", "SCH", "DE", "International Master's Award", "Rhein Institute",
            "Bonn, Germany", "2027-01-31", "Full funding",
            "A master's award for international applicants pursuing graduate study in Germany."),
    Listing("earth", "GRT", "DE", "Open Climate Research Grant", "Open Earth Fund",
            "Berlin, Germany", "2027-02-02", "€12,000",
            "Funding for open climate datasets and reproducible research projects."),
    Listing("koyo-intern", "INT", "JP", "Software Engineering Intern", "Koyo Studio",
            "Tokyo, Japan", "2027-02-05", "¥240,000 / month",
            "Work on internal tooling with an engineering mentor."),
    Listing("hanul", "SCH", "KR", "Future Leaders Scholarship", "Hanul Foundation",
            "Seoul, South Korea", "2027-02-12", "Full tuition",
            "Supports international postgraduate applicants with a record of community leadership."),
    Listing("orbit", "JOB", "Remote", "Data Analyst", "Orbit Works",
            "Remote", "2027-02-15", "$50–65k / year",
            "Analyze product usage and maintain reporting for a distributed team."),
)

# The demo releases these listings as the matching fixture sources finish.
CRAWL_LISTINGS = (
    Listing("koyo-platform", "JOB", "JP", "Platform Engineer", "Koyo Studio",
            "Osaka, Japan", "2027-02-21", "¥7–10M / year",
            "Maintain internal developer tools and deployment systems."),
    Listing("hikari-field", "SCH", "JP", "Field Research Bursary", "Hikari Research Foundation",
            "Kyoto, Japan", "2027-02-24", "¥800,000",
            "A travel and materials bursary for graduate field research."),
    Listing("mirae-summer", "INT", "KR", "Summer Research Internship", "Mirae Labs",
            "Seoul, South Korea", "2027-02-28", "₩2M / month",
            "A summer placement in the prototype testing group."),
    Listing("earth-city", "GRT", "DE", "Urban Adaptation Seed Grant", "Open Earth Fund",
            "Berlin, Germany", "2027-03-04", "€8,000",
            "Seed funding for city-led adaptation research and data collection."),
)
