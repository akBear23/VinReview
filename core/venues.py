"""Import conference deadlines. Source data is untrusted. Hand edits go through actions.save_venue."""

import io
import json
import logging
import re
import tarfile
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import yaml
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, validate_email
from django.db import connection, transaction

from core import forms_engine
from core.models import Venue, VenueForm
from core.schedule import local_deadline, zone

logger = logging.getLogger(__name__)

CCFDDL_ARCHIVE = "https://codeload.github.com/ccfddl/ccf-deadlines/tar.gz/refs/heads/main"
OPENREVIEW_API = "https://api2.openreview.net"
USER_AGENT = "venue-deadline-sync/1.0"
TIMEOUT = 60

MAX_ARCHIVE = 60 * 2**20
MAX_UNPACKED = 300 * 2**20
MAX_YAML = 200_000
MAX_JSON = 5 * 2**20
MAX_VENUES = 5_000

SECONDS_BETWEEN_REQUESTS = 1.0
RETRY_WAITS = (5, 30, 120)
MAX_FAILED_VENUES = 10


class SourceError(Exception):
    """The source cannot be trusted this time. What was imported before stays as it is."""


@dataclass(frozen=True)
class VenueRecord:
    """One submission round from one source. Deadlines are naive wall-clock times in `tz`."""

    source: str
    external_id: str
    round_no: int
    series: str
    year: int
    full_name: str
    short_name: str
    printed_deadline: datetime
    tz: str
    printed_abstract_deadline: datetime | None = None
    area: str = ""
    website: str = ""
    contact: str = ""
    location: str = ""
    dates: str = ""
    submission_fields: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class SyncReport:
    created: int
    updated: int
    errors: list[str]


# Cleaning untrusted values


def _text(value, limit: int) -> str:
    """One line of printable text. Drops control characters, which PostgreSQL or a page may choke on."""
    if not isinstance(value, str | int):
        return ""
    printable = "".join(char if char.isprintable() else " " for char in str(value))
    text = " ".join(printable.split())[:limit]
    return "" if text.upper() in ("TBD", "TBA") else text


def _url(value) -> str:
    url = _text(value, 501)
    try:
        URLValidator(schemes=["http", "https"])(url)
    except ValidationError:
        return ""
    return url if len(url) <= 500 else ""


def _email(value) -> str:
    email = _text(value, 254)
    try:
        validate_email(email)
    except ValidationError:
        return ""
    return email


def _required(text: str) -> str:
    if not text:
        raise ValueError("a required value is missing")
    return text


def _year(value) -> int:
    year = int(value)
    if not 2000 <= year <= 2100:
        raise ValueError(f"unlikely year {year}")
    return year


# ccfddl

CCFDDL_AREAS = {
    "DS": "Computer Architecture, Parallel Programming and Storage",
    "NW": "Networks",
    "SC": "Security",
    "SE": "Software Engineering and Programming Languages",
    "DB": "Databases, Data Mining and Information Retrieval",
    "CT": "Theory of Computing",
    "CG": "Graphics and Multimedia",
    "AI": "Artificial Intelligence",
    "HI": "Human-Computer Interaction",
    "MX": "Interdisciplinary",
}


def parse_ccfddl(files: Mapping[str, bytes]) -> list[VenueRecord]:
    """Every round that has a date, past years included. Malformed files and rounds are skipped."""
    records = []
    for path, content in files.items():
        try:
            conferences = yaml.safe_load(content)
        except (yaml.YAMLError, ValueError, RecursionError) as error:
            logger.warning("Skipped %s: %s", path, error)
            continue
        for conference in conferences if isinstance(conferences, list) else []:
            try:
                editions = [(edition, list(edition["timeline"])) for edition in conference["confs"]]
            except (TypeError, KeyError) as error:
                logger.warning("Skipped a conference in %s: %r", path, error)
                continue
            for edition, rounds in editions:
                for number, item in enumerate(rounds, start=1):
                    try:
                        record = _ccfddl_round(conference, edition, item, number, len(rounds))
                    except (TypeError, KeyError, ValueError, AttributeError, OverflowError) as error:
                        logger.warning("Skipped round %d in %s: %r", number, path, error)
                        continue
                    if record:
                        records.append(record)
    return records


def _ccfddl_round(conference, edition, item, number: int, rounds: int) -> VenueRecord | None:
    deadline = _ccfddl_time(item["deadline"])
    if deadline is None:
        return None
    tz = _text(edition["timezone"], 10)
    zone(tz)
    series, year = _required(_text(conference["title"], 100)), _year(edition["year"])
    comment = _text(item.get("comment"), 100)
    label = comment if comment and len(comment) <= 30 else f"Round {number}"
    return VenueRecord(
        source=Venue.Source.CCFDDL,
        external_id=_required(_text(edition["id"], 200)),
        round_no=number,
        series=series,
        year=year,
        full_name=_text(conference.get("description"), 500) or series,
        short_name=f"{series} {year}" + (f" ({label})" if rounds > 1 else ""),
        printed_deadline=deadline,
        tz=tz,
        printed_abstract_deadline=_ccfddl_time(item.get("abstract_deadline")),
        area=CCFDDL_AREAS.get(conference.get("sub"), ""),
        website=_url(edition.get("link")),
        location=_text(edition.get("place"), 300),
        dates=_text(edition.get("date"), 200),
    )


def _ccfddl_time(value) -> datetime | None:
    """None when the date is absent or not announced yet."""
    if value is None or str(value).strip().upper() in ("", "TBD", "TBA"):
        return None
    if not isinstance(value, datetime):
        value = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")
    _year(value.year)
    return value.replace(tzinfo=None)


# OpenReview

_ID_YEAR = re.compile(r"(?:^|/)(20\d\d)(?:/|$)")
_MAIN_TRACK = re.compile(
    r"((Main_)?(Conference|Symposium)|Main|(Conference_)?(Regular|Main|Research))"
    r"(_Track)?((_Round|_Cycle)_\d+)?"
)

# The site already asks for these, or they serve the conference's own administration.
_FIXED_FIELDS = {"title", "authors", "authorids", "author_names", "keywords", "abstract", "pdf"}
_ADMIN_FIELD = re.compile(
    r"e-?mail|licen[cs]e|copyright|consent|agree|acknowledg|confirm|certif|attest|declar|disclos|polic(y|ies)"
    r"|complian|checklist|code_of|conduct|release|sharing|permission|reader|signature|venue|nominat"
    r"|reciproc|reviewer|reviewing|volunteer|conflict|corresponding|contact|resubmi|previous|prior_"
    r"|dual_sub|double_sub|concurrent|anonym|openreview|submission_(id|number|history|guideline)|paper_link"
    r"|payment|registration|attend|presenter|travel|visa|financial|funding|award|student|career|country"
    r"|equipment|reassign|author_change|pledge|preprint|is_public|(^|_)(gen)?_?ai_us|llm_(us|stat)",
    re.IGNORECASE,
)


def parse_openreview(json: dict) -> list[VenueRecord]:
    """`json` is {"groups": [...], "invitations": [...]}, items as the API returns them.

    A venue group is matched to its submission invitation by id. Malformed or undated ones are skipped.
    """
    groups = {}
    for group in json.get("groups", []):
        submission_id = _content(group, "submission_id")
        if isinstance(submission_id, str):
            groups[submission_id] = group
    records = []
    for invitation in json.get("invitations", []):
        try:
            records.append(_openreview_venue(groups[invitation["id"]], invitation))
        except (TypeError, KeyError, ValueError, AttributeError, OverflowError, OSError) as error:
            logger.warning("Skipped an OpenReview venue: %r", error)
    return records


def _content(note, name: str):
    content = note.get("content") if isinstance(note, dict) else None
    entry = content.get(name) if isinstance(content, dict) else None
    return entry.get("value") if isinstance(entry, dict) else None


def _openreview_venue(group: dict, invitation: dict) -> VenueRecord:
    external_id = group["id"]
    if _text(external_id, 200) != external_id:
        raise ValueError("unusable venue id")
    if _content(group, "commitments_venue") is True or external_id.endswith("Commitment"):
        raise ValueError(f"{external_id} takes papers already reviewed elsewhere, so no draft is due there")
    closes = datetime.fromtimestamp(invitation["duedate"] / 1000, UTC)
    registration, submission = (
        _openreview_date(_content(group, "date"), name)
        for name in ("Abstract Registration", "Submission Deadline")
    )
    # With two stages the open form is the abstract registration, and only this text has the paper deadline.
    two_stages = registration and submission and closes < submission
    deadline, abstract = (submission, closes) if two_stages else (closes, None)
    # 11:59 UTC is how "23:59 AoE" is stored. The source does not record which zone the venue meant.
    tz = "AoE" if (deadline.hour, deadline.minute) == (11, 59) else "UTC"
    series, name = _openreview_names(external_id)
    year = _ID_YEAR.search(external_id)
    starts = _content(group, "start_date")
    if type(starts) is int:
        starts = f"{datetime.fromtimestamp(starts / 1000, UTC):%b %d %Y}"
    return VenueRecord(
        source=Venue.Source.OPENREVIEW,
        external_id=external_id,
        round_no=1,
        series=series,
        year=_year(year[1] if year else deadline.year),
        full_name=_text(_content(group, "title"), 500) or name,
        short_name=_text(_content(group, "subtitle"), 200) or name,
        printed_deadline=deadline.astimezone(zone(tz)).replace(tzinfo=None),
        tz=tz,
        printed_abstract_deadline=abstract and abstract.astimezone(zone(tz)).replace(tzinfo=None),
        website=_url(_content(group, "website")),
        contact=_email(_content(group, "contact")),
        location=_text(_content(group, "location"), 300),
        dates=_text(starts, 200),
        submission_fields=_submission_fields(invitation["edit"]["note"]["content"]),
    )


def _openreview_date(text, name: str) -> datetime | None:
    """Reads "Submission Deadline: Oct 09 2026 11:59AM UTC-0" out of a venue's date line."""
    pattern = name + r": (\w{3} \d\d 20\d\d \d\d:\d\d[AP]M) UTC-0"
    found = re.search(pattern, text) if isinstance(text, str) else None
    return datetime.strptime(found[1], "%b %d %Y %I:%M%p").replace(tzinfo=UTC) if found else None


def _openreview_names(external_id: str) -> tuple[str, str]:
    """ "ifaamas.org/AAMAS/2027/Demo_Track" is the series "AAMAS" and the venue "AAMAS 2027 Demo Track"."""
    year = _ID_YEAR.search(external_id)
    before = external_id[: year.start()] if year else external_id.split("/")[0]
    after = external_id[year.start() :] if year else external_id[len(before) :]
    last = before.rpartition("/")[2]
    series = _required(last.replace("_", " ") if "/" in before else last.split(".")[0].replace("_", " "))
    return series, " ".join(f"{series}{after}".replace("/", " ").replace("_", " ").split())


def _submission_fields(content: dict) -> list[dict]:
    """The venue's own questions, all optional."""
    found = []
    for name, raw in sorted(content.items(), key=lambda item: _order(item[1])):
        # A field with its own reader list is one the conference hides from its reviewers.
        if name.lower() in _FIXED_FIELDS or _ADMIN_FIELD.search(name) or "readers" in raw:
            continue
        try:
            imported = _submission_field(name, raw)
            forms_engine.check([imported])
        except (TypeError, KeyError, ValueError, AttributeError, ValidationError):
            continue
        found.append(imported)
    return found[: forms_engine.MAX_FIELDS]


def _order(raw) -> float:
    order = raw.get("order") if isinstance(raw, dict) else None
    return order if isinstance(order, int | float) else 1000


def _submission_field(name: str, raw: dict) -> dict:
    param = raw["value"]["param"]
    if "const" in param or param.get("hidden"):
        raise ValueError("not a question")
    options = [_option(item) for item in param.get("enum") or param.get("items") or []]
    if len(options) == 1:
        raise ValueError("a statement to confirm, not a question")
    kind = param["type"]
    if options:
        extra = {"kind": "choices" if kind.endswith("[]") else "choice", "options": options}
    elif kind in ("string", "string[]", "integer", "float"):
        long = param.get("markdown") or param.get("input") == "textarea"
        limit = param.get("maxLength")
        usable = type(limit) is int and 0 < limit < forms_engine.MAX_LENGTH
        extra = {
            "kind": "markdown" if long else "text",
            "max_length": limit if usable else forms_engine.MAX_LENGTH,
        }
    else:
        raise ValueError(f"no input for type {kind}")
    description = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", (raw.get("description") or "")[:2000])
    label = _text(param.get("fieldName"), 200) or name.replace("_", " ")
    label = label.title() if label.islower() else label
    return {"name": name, "label": label, "help": _text(description, 500), **extra}


def _option(item) -> dict:
    value, label = (item["value"], item.get("description")) if isinstance(item, dict) else (item, None)
    value = _required(_text(value, 300))
    return {"value": value, "label": _text(label, 300) or value}


# Downloading


def _fetch_ccfddl(now: datetime) -> tuple[list[VenueRecord], set[str]]:
    with urlopen(Request(CCFDDL_ARCHIVE, headers={"User-Agent": USER_AGENT}), timeout=TIMEOUT) as response:
        archive = _read(response, MAX_ARCHIVE)
    records = parse_ccfddl(_ccfddl_files(archive))
    return records, {record.external_id for record in records}


def _read(response, limit: int) -> bytes:
    body = response.read(limit + 1)
    if len(body) > limit:
        raise SourceError(f"the download is larger than {limit} bytes")
    return body


def _ccfddl_files(archive: bytes) -> dict[str, bytes]:
    """The conference files, read in memory. Nothing is unpacked to disk."""
    files, unpacked = {}, 0
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r|gz") as tar:
        for member in tar:
            unpacked += member.size
            if unpacked > MAX_UNPACKED:
                raise SourceError("the archive unpacks to too much data")
            wanted = member.isfile() and re.fullmatch(r"[^/]+/conference/\w+/[^/]+\.yml", member.name)
            if wanted and member.size <= MAX_YAML:
                files[member.name] = tar.extractfile(member).read()
    return files


class _OpenReview:
    """Public API reader. One request per second, or fewer when the rate-limit headers ask for that."""

    def __init__(self):
        self._next_request = 0.0
        self._closed_until: dict[str, float] = {}

    def get(self, kind: str, item_id: str) -> tuple[int, dict]:
        """The status and the first item. The item is {} when it does not exist, is private or expired."""
        for retry_wait in (*RETRY_WAITS, None):
            start = max(time.monotonic(), self._next_request, self._closed_until.get(kind, 0.0))
            time.sleep(max(0.0, start - time.monotonic()))
            self._next_request = start + SECONDS_BETWEEN_REQUESTS
            status, body = self._request(kind, item_id)
            if status == 200:
                items = json.loads(body)[kind]
                return status, items[0] if items else {}
            if status in (400, 403, 404):
                return status, {}
            if retry_wait is not None:
                time.sleep(retry_wait)
        raise SourceError(f"{kind} {item_id}: no answer, last status {status}")

    def _request(self, kind: str, item_id: str) -> tuple[int, bytes]:
        url = f"{OPENREVIEW_API}/{kind}?{urlencode({'id': item_id})}"
        try:
            with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=TIMEOUT) as response:
                status, headers, body = response.status, response.headers, _read(response, MAX_JSON)
        except HTTPError as error:
            status, headers, body = error.code, error.headers, b""
        except OSError as error:
            logger.warning("OpenReview request failed: %s", error)
            return 0, b""
        if headers.get("RateLimit-Remaining") == "0":
            reset = headers.get("RateLimit-Reset", "")
            wait = min(int(reset), 300) if reset.isdecimal() else 60
            self._closed_until[kind] = time.monotonic() + wait
        return status, body


def _fetch_openreview(now: datetime) -> tuple[list[VenueRecord], set[str]]:
    """Open venues only: the API answers 400 for a submission form that has closed."""
    api = _OpenReview()
    _, listing = api.get("groups", "active_venues")
    listed = {member for member in listing.get("members", []) if isinstance(member, str)}
    if len(listed) > MAX_VENUES:
        raise SourceError(f"{len(listed)} venues are listed")
    groups, invitations, failed = [], [], []
    for venue_id in sorted(listed):
        year = _ID_YEAR.search(venue_id)
        if year and int(year[1]) < now.year:
            continue
        try:
            group, invitation = _fetch_openreview_venue(api, venue_id)
        except (SourceError, ValueError, KeyError, TypeError, RecursionError) as error:
            failed.append(f"{venue_id}: {error}")
            logger.warning("Skipped OpenReview venue %s", failed[-1])
            if len(failed) > MAX_FAILED_VENUES:
                raise SourceError(f"too many venues failed, the last was {failed[-1]}") from error
            continue
        if group and invitation:
            groups.append(group)
            invitations.append(invitation)
    return parse_openreview({"groups": groups, "invitations": invitations}), listed


def _fetch_openreview_venue(api: _OpenReview, venue_id: str) -> tuple[dict, dict]:
    """Asks for the usual form name first, because most listed venues are closed and need nothing more."""
    form_id = f"{venue_id}/-/Submission"
    status, invitation = api.get("invitations", form_id)
    if not invitation and status != 404:
        return {}, {}
    _, group = api.get("groups", venue_id)
    named = _content(group, "submission_id")
    if not invitation and isinstance(named, str) and named != form_id:
        _, invitation = api.get("invitations", named)
    return group, invitation


# Storing

_SOURCES = {Venue.Source.CCFDDL: _fetch_ccfddl, Venue.Source.OPENREVIEW: _fetch_openreview}


def sync_venues(now: datetime) -> SyncReport:
    """Import every source. One that fails or looks wrong keeps its old data and does not stop the others."""
    created = updated = 0
    errors = []
    for source, fetch in _SOURCES.items():
        try:
            records, listed = fetch(now)
            if not connection.in_atomic_block:
                connection.close()  # It sat idle through a long download, so the server may have dropped it.
            with transaction.atomic():
                new, changed = _store(source, records, listed, now)
                _hide_duplicates()
        except Exception as error:
            logger.exception("Venue sync from %s failed, so its old data is kept", source)
            errors.append(f"{source}: {error}")
        else:
            created, updated = created + new, updated + changed
            logger.info("%s: %d records, %d new, %d changed", source, len(records), new, changed)
    return SyncReport(created, updated, errors)


def _store(source: str, records: list[VenueRecord], listed: set[str], now: datetime) -> tuple[int, int]:
    """Write new and changed rows. `listed` has every venue the source still knows, dated or not."""
    stored = Venue.objects.select_for_update().filter(source=source)
    rows = {(row.external_id, row.round_no): row for row in stored}
    spelling = {}
    if source != Venue.Source.CCFDDL:
        names = Venue.objects.filter(source=Venue.Source.CCFDDL).values_list("series", flat=True).distinct()
        spelling = {_series_key(name): name for name in names}
    open_rows = [row for row in rows.values() if row.cutoff_utc > now and not row.locked]
    new, changed, seen, still_open = [], [], [], 0
    for record in records:
        values = _values(record, spelling.get(_series_key(record.series), record.series))
        if source == Venue.Source.OPENREVIEW:
            values |= _paper_deadline(record, values)
        still_open += values["cutoff_utc"] > now
        row = rows.get((record.external_id, record.round_no))
        if row is None:
            row = Venue(source=source, external_id=record.external_id, round_no=record.round_no)
            row.synced_at = now
            new.append(row)
        elif row.locked:
            continue
        else:
            seen.append(row.pk)
            if all(getattr(row, name) == value for name, value in values.items()):
                continue
            row.revision += row.deadline != values["deadline"]
            changed.append(row)
        for name, value in values.items():
            setattr(row, name, value)
    if not records or still_open * 2 < len(open_rows):
        raise SourceError(f"only {still_open} open venues found where {len(open_rows)} were known")
    Venue.objects.bulk_create(new)
    if changed:
        Venue.objects.bulk_update(changed, [*values, "revision"])
    Venue.objects.filter(pk__in=seen).update(synced_at=now)
    _remove([row for row in open_rows if row.external_id not in listed])
    return len(new), len(changed)


def _values(record: VenueRecord, series: str) -> dict:
    cutoff, deadline = local_deadline(record.printed_deadline, record.tz)
    abstract = record.printed_abstract_deadline
    copied = ("year", "full_name", "short_name", "area", "website", "contact", "location", "dates", "tz")
    values = {name: getattr(record, name) for name in copied} | {
        "series": series,
        "cutoff_utc": cutoff,
        "deadline": deadline,
        "abstract_cutoff_utc": abstract and local_deadline(abstract, record.tz)[0],
    }
    if record.source == Venue.Source.OPENREVIEW:  # The only source that knows a venue's questions.
        fields = record.submission_fields
        values["submission_form_id"] = _form_id(series, fields) if fields else None
    return values


def _paper_deadline(record: VenueRecord, values: dict) -> dict:
    """The ccfddl paper deadline, when the open form turns out to be only the abstract registration.

    OpenReview does not say which of the two its date is. Without this the paper would look due too early.
    """
    twin = _ccfddl_twin(record.external_id, values["series"], record.year, values["cutoff_utc"])
    if twin is None or twin.abstract_cutoff_utc is None or values["abstract_cutoff_utc"]:
        return {}
    if abs(twin.abstract_cutoff_utc - values["cutoff_utc"]) > timedelta(days=1):
        return {}
    return {
        "abstract_cutoff_utc": values["cutoff_utc"],
        "cutoff_utc": twin.cutoff_utc,
        "deadline": twin.deadline,
        "tz": twin.tz,
    }


def _form_id(series: str, fields: list[dict]) -> int:
    form = {"kind": VenueForm.Kind.SUBMISSION, "series": series, "fields": fields}
    return (VenueForm.objects.filter(**form).first() or VenueForm.objects.create(**form)).pk


def _remove(gone: list[Venue]) -> None:
    """Drop venues their source no longer lists, for example after it renamed one. Those with papers stay."""
    for row in gone:
        if not row.papers.exists():
            if row.source == Venue.Source.OPENREVIEW:
                _set_twin_hidden(row, False)
            logger.info("%s is no longer listed by %s", row.short_name, row.source)
            row.delete()


def _hide_duplicates() -> None:
    """OpenReview closes the real submission form, so its main track replaces the ccfddl round."""
    for row in Venue.objects.filter(source=Venue.Source.OPENREVIEW, hidden=False):
        _set_twin_hidden(row, True)


def _set_twin_hidden(row: Venue, hidden: bool) -> None:
    twin = _ccfddl_twin(row.external_id, row.series, row.year, row.cutoff_utc)
    if twin:
        Venue.objects.filter(pk=twin.pk, locked=False).update(hidden=hidden)


def _ccfddl_twin(external_id: str, series: str, year: int, cutoff: datetime) -> Venue | None:
    """The ccfddl round of an OpenReview main track: same series and year, nearest deadline."""
    in_id = _ID_YEAR.search(external_id)
    if not in_id or not _MAIN_TRACK.fullmatch(external_id[in_id.end() :]):
        return None
    rounds = Venue.objects.filter(source=Venue.Source.CCFDDL, year=year)
    rounds = [other for other in rounds if _series_key(other.series) == _series_key(series)]
    if len({other.external_id for other in rounds}) != 1:
        return None  # Two conferences share these initials, so neither is a safe match.
    return min(rounds, key=lambda other: abs(other.cutoff_utc - cutoff))


_OTHER_NAMES = {"kdd": "sigkdd", "thewebconf": "www"}


def _series_key(name: str) -> str:
    """Compares "IEEE CEC" with "CEC" and "RecSys" with "RECSYS"."""
    name = re.sub(r"^(ieee|acm)[ /-]", "", name.casefold())
    key = re.sub(r"\W", "", name) or name
    return _OTHER_NAMES.get(key, key)
