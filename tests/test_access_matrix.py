"""Who may reach each route. A new route fails here until it is added to MATRIX."""

from dataclasses import dataclass, field
from datetime import timedelta

import pytest
from django.contrib import admin
from django.contrib.messages import get_messages
from django.db import transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from config.urls import urlpatterns
from core.models import Draft, Highlight, Paper, Reply, Review, TickRun
from tests.conftest import REVIEW, pdf_file

ROLES = [
    "owner", "coauthor", "reviewer", "done_reviewer", "viewer", "invited", "lead", "admin", "stranger",
]  # fmt: skip
EVERYONE = set(ROLES)
AUTHORS = {"owner", "coauthor"}
READERS = AUTHORS | {"reviewer", "done_reviewer", "viewer"}


@dataclass
class Case:
    """`refused` roles may know the thing exists but get an error message instead of success."""

    allowed: set[str]
    args: str = ""
    post: dict | None = None
    json: dict | None = None
    refused: set[str] = field(default_factory=set)


def in_60_days() -> str:
    return str(timezone.localdate() + timedelta(60))


HIGHLIGHT = {"page": 1, "rects": [[1, 2, 3, 4]], "quote": "q", "body": "b"}

PUBLIC = {"login", "logout", "signup", "password_link", "password_link_sent", "set_password", "health"}

MATRIX = {
    "security": [Case(EVERYONE)],
    "preview": [Case(EVERYONE, post={"text": "x"})],
    "people_search": [Case(EVERYONE)],
    "tasks": [Case(EVERYONE)],
    "notifications": [Case(EVERYONE)],
    "notifications_read": [Case(EVERYONE, post={})],
    "activity": [Case(EVERYONE)],
    "search": [Case(EVERYONE)],
    "home": [Case(EVERYONE)],
    "venues": [Case(EVERYONE)],
    "venue_series": [Case(EVERYONE, "venue.series")],
    "venue": [Case(EVERYONE, "venue.id")],
    "paper_new": [Case(EVERYONE)],
    "author_console": [Case(EVERYONE, "venue.id")],
    "reviewer_console": [Case(EVERYONE, "venue.id")],
    "other_author_console": [Case(EVERYONE)],
    "other_reviewer_console": [Case(EVERYONE)],
    "profile": [Case(EVERYONE)],
    "profile_edit": [Case(EVERYONE)],
    "person": [Case(EVERYONE, "stranger.id")],
    "forum": [Case(READERS | {"invited", "lead"}, "paper.id")],
    "paper_people": [Case({"owner"}, "paper.id")],
    "paper_log": [Case(AUTHORS, "paper.id")],
    "paper_invite": [
        Case({"owner"}, "paper.id"),
        Case({"owner"}, "paper.id", post={"email": "new.person@vinuni.edu.vn", "role": "reviewer"}),
    ],
    "paper_coauthors": [Case({"owner"}, "paper.id", post={"coauthors": ["someone@example.org"]})],
    "paper_deadline": [
        Case({"owner"}, "paper.id"),
        Case({"owner"}, "paper.id", post={"deadline": in_60_days}),
    ],
    "draft_upload": [Case({"owner"}, "paper.id", post={"pdf": pdf_file})],
    "paper_close": [Case({"owner"}, "paper.id", post={})],
    "respond": [Case({"invited"}, "participants.invited.id", post={"accept": "yes"})],
    "remove": [Case({"owner"}, "participants.reviewer.id", post={})],
    "review": [
        Case({"reviewer"}, "participants.reviewer.id", post=REVIEW | {"action": "submit", "signed": "no"}),
        Case(set(), "participants.done_reviewer.id", post=REVIEW, refused={"done_reviewer"}),
    ],
    "reveal": [Case({"done_reviewer"}, "participants.done_reviewer.id", post={})],
    "draft": [Case(READERS, "draft.id")],
    "draft_file": [Case(READERS, "draft.id")],
    "draft_access": [Case({"owner"}, "draft.id", post={"person": "viewer.id", "allowed": "no"})],
    "highlight_add": [Case({"reviewer"}, "draft.id", json=HIGHLIGHT, refused={"done_reviewer"})],
    "highlight_delete": [Case({"reviewer"}, "highlight.id", post={})],
    "reply": [Case(AUTHORS | {"done_reviewer"}, "submitted.id", post={"body": "Thanks"})],
    "lab": [Case({"lead"})],
    "lab_schedule": [Case({"lead"}, "lab.id", post={"request": 28, "draft": 14, "review": 7})],
    "lab_quota": [Case({"lead"}, "owner.id", post={"n": 1})],
}


def lookup(world, path: str):
    value = world
    for name in path.split("."):
        value = value[name] if isinstance(value, dict) else getattr(value, name)
    return value


def call(client, route: str, case: Case, world):
    url = reverse(route, args=[lookup(world, case.args)] if case.args else [])
    if case.json is not None:
        return client.post(
            url, case.json, content_type="application/json", headers={"Accept": "application/json"}
        )
    if case.post is None:
        return client.get(url)
    data = {name: value() if callable(value) else value for name, value in case.post.items()}
    if "person" in data:
        data["person"] = lookup(world, data["person"])
    return client.post(url, data)


def outcome(response) -> str:
    if response.streaming:
        assert b"".join(response)
    if response.status_code == 404:
        return "not found"
    if response.status_code == 400 or any(
        m.level_tag == "error" for m in get_messages(response.wsgi_request)
    ):
        return "refused"
    return "ok" if response.status_code < 400 else f"status {response.status_code}"


def test_every_route_is_declared():
    routes = {pattern.name for pattern in urlpatterns if getattr(pattern, "name", None)}
    assert routes == MATRIX.keys() | PUBLIC


@pytest.mark.parametrize("route", MATRIX)
def test_access(route, world):
    for case in MATRIX[route]:
        expected, actual = {}, {}
        for role in ROLES:
            expected[role] = (
                "ok" if role in case.allowed else "refused" if role in case.refused else "not found"
            )
            client = Client()
            client.force_login(getattr(world, role))
            with transaction.atomic():
                actual[role] = outcome(call(client, route, case, world))
                transaction.set_rollback(True)
        assert actual == expected
        anonymous = call(Client(), route, case, world)
        assert anonymous.status_code == 302 and anonymous.url.startswith(reverse("login"))


def test_health_needs_a_recent_tick(world, client):
    assert client.get(reverse("health")).status_code == 503
    TickRun.objects.create(finished_at=timezone.now())
    assert client.get(reverse("health")).status_code == 200


def test_only_admins_reach_the_admin_site_and_it_never_lists_paper_content(world):
    for role in ROLES:
        client = Client()
        client.force_login(getattr(world, role))
        assert (client.get(reverse("admin:index")).status_code == 200) == (role == "admin")
    assert not {Paper, Draft, Review, Highlight, Reply} & admin.site._registry.keys()
