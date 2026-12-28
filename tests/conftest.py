"""Tests run as the restricted app role. Migrations run as the owner role, as in production."""

import os
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest
from django.core.files.base import ContentFile
from django.db import connections
from django.utils import timezone

from core import actions
from core.models import Draft, Highlight, Lab, Paper, Participant, Person, Review, Venue
from scripts import devdb

PDF = b"%PDF-1.4\nnot really a document"
REVIEW = {"summary": "S", "strengths": "Clear", "weaknesses": "Short", "rating": 4, "confidence": 3}


@pytest.fixture(scope="session")
def django_db_setup(django_db_blocker):
    if "DB_HOST" not in os.environ:
        devdb.start()
    owner, app = connections["owner"], connections["default"]
    with django_db_blocker.unblock():
        name = owner.creation.create_test_db(verbosity=0, autoclobber=True, serialize=False)
        app.close()
        original, app.settings_dict["NAME"] = app.settings_dict["NAME"], name
    yield
    with django_db_blocker.unblock():
        app.close()
        owner.creation.destroy_test_db(original, verbosity=0)


@pytest.fixture(autouse=True)
def pdf_root(settings, tmp_path):
    settings.PDF_ROOT = tmp_path / "pdf"
    return settings.PDF_ROOT


def pdf_file(content: bytes = PDF) -> ContentFile:
    return ContentFile(content, name="draft.pdf")


def make_person(name: str, **fields) -> Person:
    person = Person(email=f"{name.lower().replace(' ', '.')}@vinuni.edu.vn", name=name, **fields)
    person.set_password("correct horse battery")
    person.save()
    return person


def make_venue(admin: Person, days_left: int = 40, **fields) -> Venue:
    midnight = datetime.combine(timezone.localdate() + timedelta(days_left), datetime.min.time())
    details = {
        "series": "TESTCONF",
        "short_name": "TESTCONF 2030",
        "full_name": "Conference on Tests",
    } | fields
    return Venue.objects.get(
        pk=actions.save_venue(
            admin,
            actions.VenueInput(year=2030, printed_deadline=midnight.replace(hour=12), tz="UTC+7", **details),
        )
    )


def register(owner: Person, *, days_left: int = 40, **fields) -> Paper:
    details = {"title": "A Study of Tests", "abstract": "We test.", "keywords": ["Testing"]} | fields
    if "venue_id" not in details:
        details["deadline"] = timezone.localdate() + timedelta(days_left)
    return Paper.objects.get(pk=actions.register_paper(owner, actions.PaperInput(**details)))


def join(paper: Paper, person: Person, role: str = "reviewer") -> Participant:
    participant_id = actions.invite(paper.owner, paper.id, person.email, role)
    actions.respond(person, participant_id, accept=True)
    return Participant.objects.get(pk=participant_id)


@dataclass
class World:
    """One paper with every role. `reviewer` is still writing, `done_reviewer` submitted anonymously."""

    lab: Lab
    owner: Person
    coauthor: Person
    reviewer: Person
    done_reviewer: Person
    viewer: Person
    invited: Person
    lead: Person
    admin: Person
    stranger: Person
    venue: Venue
    paper: Paper
    draft: Draft
    participants: dict[str, Participant]
    submitted: Review
    highlight: Highlight


@pytest.fixture
def world(db) -> World:
    lead, admin = make_person("Lead Lam"), make_person("Admin An", is_admin=True)
    lab = Lab.objects.create(name="Systems Lab", lead=lead)
    owner = make_person("Owner Oanh", lab=lab)
    people = {
        name: make_person(full_name)
        for name, full_name in {
            "coauthor": "Coauthor Chi",
            "reviewer": "Writing Vy",
            "done_reviewer": "Hidden Hoa",
            "viewer": "Viewer Viet",
            "invited": "Invited Yen",
            "stranger": "Stranger Son",
        }.items()
    }
    venue = make_venue(admin)
    paper = register(owner, venue_id=venue.id, coauthors=[people["coauthor"].email], pdf=pdf_file())
    draft = paper.drafts.get()
    participants = {
        "reviewer": join(paper, people["reviewer"]),
        "done_reviewer": join(paper, people["done_reviewer"]),
        "viewer": join(paper, people["viewer"], "viewer"),
    }
    invited_id = actions.invite(owner, paper.id, people["invited"].email, "reviewer")
    participants["invited"] = Participant.objects.get(pk=invited_id)
    note = actions.HighlightInput(
        page=1, rects=[[10, 10, 90, 20]], quote="we test", body="Unfinished thought"
    )
    highlight_id = actions.add_highlight(people["reviewer"], draft.id, note)
    actions.save_review(
        people["done_reviewer"], participants["done_reviewer"].id, REVIEW, submit=True, signed=False
    )
    return World(
        lab=lab,
        owner=owner,
        lead=lead,
        admin=admin,
        **people,
        venue=venue,
        paper=paper,
        draft=draft,
        participants=participants,
        submitted=participants["done_reviewer"].review,
        highlight=Highlight.objects.get(pk=highlight_id),
    )
