"""Importing deadlines. Answers are recorded from the two sources and cut down, with contacts replaced."""

import copy
import io
import json
import tarfile
from datetime import UTC, date, datetime, timedelta
from email.message import Message
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.management import CommandError, call_command

from core import venues
from core.models import Venue, VenueForm
from core.venues import parse_ccfddl, parse_openreview, sync_venues
from tests.conftest import register

NOW = datetime(2026, 12, 28, 3, tzinfo=UTC)

AAMAS = """
- title: AAMAS
  description: International Conference on Autonomous Agents and Multiagent Systems
  sub: AI
  confs:
    - year: 2027
      id: aamas27
      link: https://warwick.ac.uk/fac/sci/dcs/aamas2027/
      timeline:
        - abstract_deadline: '2027-01-03 23:59:59'
          deadline: '2027-01-10 23:59:59'
          comment: 'Main track'
        - deadline: 'TBD'
        - deadline: '2027-03-11 23:59:59'
          comment: 'AAAI fast track; eligible AAAI-27 Main Technical Track resubmissions only'
      timezone: AoE
      date: May 3-7, 2027
      place: Hanoi, Vietnam
"""
NEURIPS = """
- title: NeurIPS
  description: Conference on Neural Information Processing Systems
  sub: AI
  confs:
    - year: 2026
      id: nips26
      link: https://neurips.cc/Conferences/2026
      timeline:
        - abstract_deadline: '2026-05-05 11:59:59'
          deadline: '2026-05-07 11:59:59'
      timezone: UTC+0
      date: December 8-10 (Sydney), 2026
      place: Sydney, Australia
    - year: 2027
      id: nips27
      link: javascript:alert(1)
      timeline:
        - deadline: '2027-05-15 13:00:00'
      timezone: PT
      date: TBD
      place: TBD
"""
DEMO = "ifaamas.org/AAMAS/2027/Demo_Track"
MAIN = "ifaamas.org/AAMAS/2027/Conference"


def group(venue_id, **content):
    values = {
        "submission_id": f"{venue_id}/-/Submission",
        "title": "The 26th International Conference on Autonomous Agents and Multiagent Systems - Demo Track",
        "subtitle": "AAMAS2027- Demo Track",
        "website": "https://warwick.ac.uk/fac/sci/dcs/aamas2027/",
        "contact": "chairs@example.org",
        "location": "Hanoi, Vietnam",
        "start_date": 1809309600000,
        "date": "",
        "commitments_venue": False,
    } | content
    return {"id": venue_id, "content": {name: {"value": value} for name, value in values.items()}}


def invitation(venue_id, due=datetime(2027, 1, 12, 11, 59, tzinfo=UTC), **fields):
    restricted = [venue_id, venue_id + "/Submission${{4/id}/number}/Authors"]
    agree = {"type": "string", "enum": ["We authorize the release of our submission."], "input": "radio"}
    text = {"type": "string", "maxLength": 5000, "markdown": True, "input": "textarea"}
    content = {
        "title": {"order": 1, "value": {"param": {"type": "string", "regex": "^.{1,250}$"}}},
        "authors": {"order": 2, "value": {"param": {"type": "author{}"}}, "readers": restricted},
        "keywords": {"order": 4, "value": {"param": {"type": "string[]", "regex": ".+"}}},
        "TLDR": {
            "order": 5,
            "description": '"Too Long; Didn\'t Read": a short sentence describing your paper',
            "value": {"param": {"fieldName": "TL;DR", "type": "string", "maxLength": 250, "optional": True}},
        },
        "abstract": {"order": 6, "value": {"param": text}},
        "pdf": {"order": 7, "value": {"param": {"type": "file", "extensions": ["pdf"]}}},
        "data_release": {"order": 51, "value": {"param": agree}},
        "venue": {"value": {"param": {"const": "AAMAS 2027 Demo Track Submission", "hidden": True}}},
    } | fields
    return {
        "id": f"{venue_id}/-/Submission",
        "duedate": int(due.timestamp() * 1000),
        "edit": {"note": {"license": {"param": {"enum": ["CC BY 4.0"]}}, "content": content}},
    }


def question(order, kind="string", **param):
    return {"order": order, "value": {"param": {"type": kind, **param}}}


def archive(files: dict[str, bytes]) -> bytes:
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        for name, content in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
    return packed.getvalue()


class Internet:
    """Both sources, as the importer sees them, on a clock that only sleeping moves."""

    def __init__(self):
        self.conferences = {"AI/aamas": AAMAS, "AI/nips": NEURIPS}
        self.groups = {DEMO: group(DEMO)}
        self.invitations = {DEMO: invitation(DEMO)}
        self.listed = [DEMO, "ICML.cc/2027/Conference", "ISAPh/2024/Symposium"]
        self.broken: set[str] = set()
        self.allowance = None
        self.requests: list[tuple[float, str, str]] = []
        self.clock = 1000.0

    def sleep(self, seconds):
        self.clock += seconds

    def urlopen(self, request, timeout):
        assert request.get_header("User-agent") == venues.USER_AGENT and request.data is None
        url = urlsplit(request.full_url)
        kind, item = url.path.strip("/"), parse_qs(url.query).get("id", [""])[0]
        self.requests.append((self.clock, kind, item))
        source = "ccfddl" if url.hostname == "codeload.github.com" else "openreview"
        if source in self.broken or item in self.broken:
            raise HTTPError(request.full_url, 500, "broken", Message(), None)
        if source == "ccfddl":
            files = {f"main/conference/{k}.yml": v.encode() for k, v in self.conferences.items()}
            return self._answer(archive(files))
        if item == "active_venues":
            found = {"id": item, "members": self.listed}
        elif kind == "groups":
            found = self.groups.get(item)
        else:
            found = next((i for i in self.invitations.values() if i["id"] == item), None)
        if found is None:
            raise HTTPError(request.full_url, 404, "not found", self._headers(), None)
        return self._answer(json.dumps({kind: [found]}).encode())

    def _answer(self, body: bytes):
        response = io.BytesIO(body)
        response.status, response.headers = 200, self._headers()
        return response

    def _headers(self) -> Message:
        headers = Message()
        if self.allowance is not None:
            headers["RateLimit-Remaining"] = str(max(0, self.allowance - len(self.requests)))
            headers["RateLimit-Reset"] = "42"
        return headers


@pytest.fixture
def internet(monkeypatch) -> Internet:
    fake = Internet()
    monkeypatch.setattr(venues, "urlopen", fake.urlopen)
    monkeypatch.setattr(venues, "time", SimpleNamespace(sleep=fake.sleep, monotonic=lambda: fake.clock))
    return fake


# Parsing


def test_ccfddl_rounds_keep_their_place_and_undated_ones_are_skipped():
    first, third = parse_ccfddl({"aamas.yml": AAMAS.encode()})
    assert (first.external_id, first.round_no, first.short_name) == ("aamas27", 1, "AAMAS 2027 (Main track)")
    assert (third.round_no, third.short_name) == (3, "AAMAS 2027 (Round 3)")
    assert first.printed_deadline == datetime(2027, 1, 10, 23, 59, 59) and first.tz == "AoE"
    assert first.printed_abstract_deadline == datetime(2027, 1, 3, 23, 59, 59)
    assert (first.area, first.location, first.dates) == (
        "Artificial Intelligence", "Hanoi, Vietnam", "May 3-7, 2027",
    )  # fmt: skip


def test_ccfddl_unsafe_values_are_dropped_and_bad_entries_do_not_stop_the_rest():
    records = parse_ccfddl(
        {
            "tag.yml": b"!!python/object/apply:os.system ['true']",
            "text.yml": b"just text",
            "shape.yml": b"- title: X\n- 3\n- {title: Y, confs: [{year: 2027, timeline: 4}]}",
            "zone.yml": AAMAS.replace("AoE", "Mars").encode(),
            "nips.yml": NEURIPS.encode(),
        }
    )
    assert [record.external_id for record in records] == ["nips26", "nips27"]
    assert (records[1].website, records[1].location, records[1].dates) == ("", "", "")


def test_openreview_venue_and_its_optional_questions():
    fields = {
        "track": question(8, enum=["Long", "Short"], input="radio"),
        "topics": question(9, "string[]", items=[{"value": "a", "description": "Agents"}, {"value": "b"}]),
        "email_sharing": question(50, enum=["Yes", "No"]),
        "prize": question(52, enum=["Yes", "No"]) | {"readers": [DEMO]},
        "supplementary_material": question(53, "file"),
        "visa_needs": question(55, enum=["Yes", "No"]),
        "bad name!": question(54),
    }
    (record,) = parse_openreview({"groups": [group(DEMO)], "invitations": [invitation(DEMO, **fields)]})
    assert (record.external_id, record.series, record.year) == (DEMO, "AAMAS", 2027)
    assert (record.printed_deadline, record.tz) == (datetime(2027, 1, 11, 23, 59), "AoE")
    assert (record.short_name, record.dates) == ("AAMAS2027- Demo Track", "May 03 2027")
    assert (record.contact, record.location) == ("chairs@example.org", "Hanoi, Vietnam")
    assert [(f["name"], f["label"], f["kind"]) for f in record.submission_fields] == [
        ("TLDR", "TL;DR", "text"), ("track", "Track", "choice"), ("topics", "Topics", "choices"),
    ]  # fmt: skip
    assert not any(f.get("required") for f in record.submission_fields)
    assert record.submission_fields[2]["options"][0] == {"value": "a", "label": "Agents"}


def test_openreview_abstract_registration_is_not_the_paper_deadline():
    text = (
        "Submission Start: Dec 01 2026 12:00PM UTC-0, Abstract Registration: Jan 12 2027 11:59AM UTC-0, "
        "Submission Deadline: Jan 19 2027 11:59AM UTC-0"
    )
    (record,) = parse_openreview({"groups": [group(MAIN, date=text)], "invitations": [invitation(MAIN)]})
    assert record.printed_abstract_deadline == datetime(2027, 1, 11, 23, 59)
    assert record.printed_deadline == datetime(2027, 1, 18, 23, 59)


def test_openreview_skips_what_it_cannot_use():
    hostile = group(
        "NeurIPS.cc/2027/Conference", website="javascript:alert(1)", contact="x", title="A\x00\u202eB"
    )
    undated = invitation("ICML.cc/2027/Conference") | {"duedate": None}
    commitment = "aclweb.org/NAACL/2027/Conference"
    records = parse_openreview(
        {
            "groups": [
                hostile, None, {"id": 3}, group("ICML.cc/2027/Conference"),
                group(commitment, commitments_venue=True),
            ],
            "invitations": [
                invitation("NeurIPS.cc/2027/Conference"), {}, 7, undated, invitation(commitment),
                invitation("No.group/2027/Conference"),
            ],
        }
    )  # fmt: skip
    assert [(r.series, r.website, r.contact, r.full_name) for r in records] == [("NeurIPS", "", "", "A B")]


# Syncing


def rows(source):
    return {(v.external_id, v.round_no): v for v in Venue.objects.filter(source=source)}


def test_first_sync_imports_both_sources_and_a_second_changes_nothing(db, internet):
    report = sync_venues(NOW)
    assert (report.created, report.updated, report.errors) == (5, 0, [])
    aoe = rows("ccfddl")["aamas27", 1]
    assert aoe.cutoff_utc == datetime(2027, 1, 11, 11, 59, 59, tzinfo=UTC) and aoe.deadline == date(
        2027, 1, 10
    )
    pacific = rows("ccfddl")["nips27", 1]
    assert pacific.cutoff_utc == datetime(2027, 5, 15, 20, tzinfo=UTC) and pacific.deadline == date(
        2027, 5, 15
    )
    demo = rows("openreview")[DEMO, 1]
    assert [field.name for field in demo.submission_form.schema] == ["TLDR"]
    assert "ISAPh/2024/Symposium" not in {item for _, _, item in internet.requests}

    later = NOW + timedelta(days=1)
    report = sync_venues(later)
    assert (report.created, report.updated, report.errors) == (0, 0, [])
    assert VenueForm.objects.filter(kind="submission").count() == 1
    assert set(Venue.objects.values_list("synced_at", flat=True)) == {later}


def test_a_moved_deadline_raises_the_revision_and_leaves_papers_alone(world, internet):
    sync_venues(NOW)
    venue = rows("ccfddl")["nips27", 1]
    paper = register(world.owner, venue_id=venue.id)
    internet.conferences["AI/nips"] = NEURIPS.replace("2027-05-15 13", "2027-05-22 13")
    assert sync_venues(NOW).updated == 1
    venue.refresh_from_db()
    assert (venue.deadline, venue.revision) == (date(2027, 5, 22), 2)
    paper.refresh_from_db()
    assert (paper.deadline, paper.venue_revision_seen) == (date(2027, 5, 15), 1)


def test_locked_venues_are_never_overwritten(db, internet):
    sync_venues(NOW)
    Venue.objects.filter(external_id="nips27").update(locked=True, full_name="Corrected by hand")
    internet.conferences["AI/nips"] = NEURIPS.replace("2027-05-15 13", "2027-05-22 13")
    assert sync_venues(NOW).updated == 0
    venue = rows("ccfddl")["nips27", 1]
    assert (venue.full_name, venue.deadline, venue.revision) == ("Corrected by hand", date(2027, 5, 15), 1)


@pytest.mark.parametrize("broken, other", [("ccfddl", "openreview"), ("openreview", "ccfddl")])
def test_a_broken_source_keeps_its_data_and_does_not_stop_the_other(db, internet, broken, other):
    sync_venues(NOW)
    before = list(Venue.objects.filter(source=broken).order_by("pk").values())
    internet.broken.add(broken)
    later = NOW + timedelta(days=1)
    report = sync_venues(later)
    assert len(report.errors) == 1 and report.errors[0].startswith(broken)
    assert list(Venue.objects.filter(source=broken).order_by("pk").values()) == before
    assert set(Venue.objects.filter(source=other).values_list("synced_at", flat=True)) == {later}


def test_an_abnormal_shrink_changes_nothing(db, internet):
    sync_venues(NOW)
    before = list(Venue.objects.order_by("pk").values())
    internet.conferences = {"AI/nips": NEURIPS.split("    - year: 2027")[0]}
    internet.listed = []
    report = sync_venues(NOW + timedelta(days=1))
    assert len(report.errors) == 2 and "only 0 open venues" in report.errors[0]
    assert list(Venue.objects.order_by("pk").values()) == before


def test_venues_no_longer_listed_go_unless_they_have_papers(world, internet):
    internet.conferences["AI/x"] = AAMAS.replace("aamas27", "old-a").replace("AAMAS", "OLDA")
    sync_venues(NOW)
    register(world.owner, venue_id=rows("ccfddl")["old-a", 3].id)
    del internet.conferences["AI/x"]
    assert sync_venues(NOW).errors == []
    assert {key for key in rows("ccfddl") if key[0].startswith("old")} == {("old-a", 3)}


def test_a_closed_form_does_not_remove_its_venue(db, internet):
    other = "SaTML/2027/Conference"
    internet.listed.append(other)
    internet.groups[other], internet.invitations[other] = group(other), invitation(other)
    sync_venues(NOW)
    del internet.invitations[other]
    assert sync_venues(NOW).errors == []
    assert (other, 1) in rows("openreview")


def test_changed_and_removed_questions_reach_every_venue(db, internet):
    first = "A_Conf.org/2027/Conference"
    internet.listed.append(first)
    internet.groups[first], internet.invitations[first] = group(first), invitation(first)
    sync_venues(NOW)
    track = question(8, enum=["Long", "Short"], optional=True)
    internet.invitations[first]["edit"]["note"]["content"]["track"] = track
    del internet.invitations[DEMO]["edit"]["note"]["content"]["TLDR"]
    assert sync_venues(NOW).updated == 2
    found = rows("openreview")
    assert [field.name for field in found[first, 1].submission_form.schema] == ["TLDR", "track"]
    assert found[DEMO, 1].submission_form is None


def test_openreview_replaces_only_the_matching_ccfddl_round(db, internet):
    internet.listed.append(MAIN)
    internet.groups[MAIN], internet.invitations[MAIN] = group(MAIN), invitation(MAIN)
    sync_venues(NOW)
    hidden = Venue.objects.filter(hidden=True)
    assert [(v.source, v.external_id, v.round_no) for v in hidden] == [("ccfddl", "aamas27", 1)]
    assert Venue.objects.filter(external_id=MAIN, hidden=False).exists()

    # The main track leaves OpenReview before its deadline, so the ccfddl round is needed again.
    internet.listed.remove(MAIN)
    sync_venues(NOW)
    assert not Venue.objects.filter(hidden=True).exists()


def test_an_open_abstract_registration_takes_its_paper_deadline_from_ccfddl(db, internet):
    registration = datetime(2027, 1, 4, 12, tzinfo=UTC)
    internet.listed.append(MAIN)
    internet.groups[MAIN], internet.invitations[MAIN] = group(MAIN), invitation(MAIN, due=registration)
    for _ in range(2):
        sync_venues(NOW)
        venue = rows("openreview")[MAIN, 1]
        assert venue.abstract_cutoff_utc == registration
        assert (venue.deadline, venue.tz, venue.revision) == (date(2027, 1, 10), "AoE", 1)
    assert Venue.objects.get(hidden=True).external_id == "aamas27"


def test_one_unreachable_venue_is_skipped_but_many_fail_the_source(db, internet):
    internet.listed.append("bad/2027/A")
    internet.broken.add("bad/2027/A/-/Submission")
    assert sync_venues(NOW).errors == []
    many = [f"bad/2027/{n}" for n in range(venues.MAX_FAILED_VENUES + 1)]
    internet.listed += many
    internet.broken |= {f"{name}/-/Submission" for name in many}
    assert "too many venues failed" in sync_venues(NOW).errors[0]


def test_requests_are_a_second_apart_and_stop_when_the_allowance_is_used(db, internet):
    internet.allowance = 3
    sync_venues(NOW)
    calls = [(at, kind) for at, kind, item in internet.requests if item]
    gaps = [later - sooner for (sooner, _), (later, _) in zip(calls, calls[1:], strict=False)]
    assert len(calls) == 5 and min(gaps) >= 1
    assert max(gaps) >= 41


def test_a_form_with_another_name_is_found(db, internet):
    late = "coling-iccl.org/COLING/2027/Workshop/X"
    internet.listed.append(late)
    internet.groups[late] = group(late, submission_id=f"{late}/-/Paper")
    internet.invitations[late] = invitation(late) | {"id": f"{late}/-/Paper"}
    sync_venues(NOW)
    assert rows("openreview")[late, 1].series == "COLING"


def test_the_archive_is_read_in_memory_within_limits(monkeypatch):
    packed = archive(
        {
            "main/conference/AI/a.yml": b"[]",
            "main/conference/AI/huge.yml": b" " * (venues.MAX_YAML + 1),
            "main/conference/../../../etc/passwd.yml": b"x",
            "main/accept_rates/AI/a.yml": b"x",
        }
    )
    assert venues._ccfddl_files(packed) == {"main/conference/AI/a.yml": b"[]"}
    monkeypatch.setattr(venues, "MAX_UNPACKED", 10_000)
    with pytest.raises(venues.SourceError):
        venues._ccfddl_files(packed)


def test_the_command_fails_loudly(db, internet, capsys):
    call_command("sync_venues")
    assert "5 created" in capsys.readouterr().out
    internet.broken.add("ccfddl")
    with pytest.raises(CommandError, match="ccfddl"):
        call_command("sync_venues")


def test_fields_from_a_hostile_form_are_bounded():
    many = {f"q{n}": question(n) for n in range(200)}
    huge = {"big": question(1, enum=[str(n) for n in range(5000)]), "nested": {"value": {"param": []}}}
    content = copy.deepcopy(many) | huge
    (record,) = parse_openreview({"groups": [group(DEMO)], "invitations": [invitation(DEMO, **content)]})
    names = {field["name"] for field in record.submission_fields}
    assert len(names) == 60 and not names & huge.keys()
