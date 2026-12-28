"""Tasks, Notifications, Activity and Search as each role sees them."""

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core import actions, feeds
from core.models import EmailLog
from mail.outbox import tick
from tests.conftest import REVIEW, join, make_person, make_venue, pdf_file, register

LISTS = ["home", "venue", "tasks", "activity"]
ROLES = ["owner", "coauthor", "reviewer", "done_reviewer", "viewer", "invited", "lead", "admin", "stranger"]


@pytest.fixture
def get(client):
    def get(person, name, **query) -> str:
        client.force_login(person)
        response = client.get(reverse(name), query)
        assert response.status_code == 200
        return response.content.decode()

    return get


def lines(person) -> set[tuple[str, str]]:
    return {(event.who, event.text) for event in feeds.activity(person)}


def test_tasks_are_grouped_by_venue_and_link_to_the_work(world, get):
    page = get(world.owner, "tasks")
    assert "TESTCONF 2030" in page and "1 pending task and 2 completed tasks" in page
    page = get(world.reviewer, "tasks")
    assert "1 pending task and 1 completed task<" in page
    assert reverse("draft", args=[world.draft.id]) in page
    paper = register(world.owner, title="Elsewhere")
    page = get(world.owner, "tasks")
    assert reverse("paper_people", args=[paper.id]) + "#upload" in page
    assert page.count('<details class="task-group"') == 2 and "Other venue" in page
    assert "You have no tasks" in get(world.stranger, "tasks")


def test_people_who_lost_access_have_no_tasks_there(world, get):
    actions.remove(world.owner, world.participants["reviewer"].id)
    actions.respond(world.invited, world.participants["invited"].id, accept=False)
    for role in ("reviewer", "invited"):
        assert world.paper.title not in get(getattr(world, role), "tasks")


def test_notifications_show_and_mark_messages(world, get, client):
    tick(timezone.now())
    page = get(world.owner, "notifications")
    count = world.owner.emails.count()
    assert count > 1 and page.count("<article") == count and "Mark All as Read" in page
    assert 'aria-label="unread"' in page
    first = world.owner.emails.first()
    foreign = world.invited.emails.first()
    client.post(reverse("notifications_read"), {"id": [first.id, foreign.id]})
    assert world.owner.emails.filter(read_at=None).count() == count - 1
    assert world.invited.emails.filter(read_at=None).exists()
    client.post(reverse("notifications_read"))
    page = get(world.owner, "notifications")
    assert "Mark All as Read" not in page and 'aria-label="unread"' not in page


def test_bad_message_ids_are_refused(world, client):
    client.force_login(world.owner)
    assert client.post(reverse("notifications_read"), {"id": "x"}).status_code == 302
    assert not EmailLog.objects.exclude(read_at=None).exists()


def test_message_text_is_escaped(world, get):
    register(world.owner, title="<script>alert(1)</script>", coauthors=[])
    paper = world.owner.owned_papers.latest("id")
    actions.invite(world.owner, paper.id, world.stranger.email, "reviewer")
    tick(timezone.now())
    for name in ("notifications", "tasks", "activity"):
        page = get(world.stranger, name)
        assert "<script>alert" not in page and "&lt;script&gt;alert" in page


def test_activity_by_role(world):
    done = world.participants["done_reviewer"]
    actions.add_reply(world.coauthor, world.submitted.id, None, "Thanks")
    actions.add_reply(world.done_reviewer, world.submitted.id, None, "Welcome")
    signature = f"Reviewer {done.alias}"
    owner = lines(world.owner)
    assert {
        ("You", "registered a paper"),
        ("You", "uploaded draft v1"),
        ("You", "invited a reviewer"),
        ("A reviewer you invited", "accepted an invitation"),
        (signature, "submitted a review"),
        (signature, "replied to a review"),
        ("The authors", "replied to a review"),
    } <= owner
    assert (signature, "submitted a review") in lines(world.coauthor)
    assert not {who for who, text in lines(world.coauthor) if "invit" in text}
    assert ("You", "submitted a review") in lines(world.done_reviewer)
    assert ("Owner Oanh", "invited you as a reviewer") in lines(world.invited)
    for role in ("reviewer", "viewer", "invited"):
        assert not {
            text for _, text in lines(getattr(world, role)) if "review" in text and "as a" not in text
        }
    assert ("Owner Oanh", "uploaded draft v1") not in lines(world.invited)
    assert lines(world.lead) == {("An author", "registered a paper"), (signature, "submitted a review")}
    assert lines(world.stranger) == lines(world.admin) == set()


@pytest.mark.parametrize("role, names", [("lead", [*LISTS, "lab"]), ("reviewer", LISTS)])
def test_more_papers_do_not_take_more_queries(world, client, role, names):
    client.force_login(getattr(world, role))

    def queries() -> dict[str, int]:
        counts = {}
        for name in names:
            with CaptureQueriesContext(connection) as captured:
                url = reverse(name, args=[world.venue.id] if name == "venue" else [])
                assert client.get(url).status_code == 200
            counts[name] = len(captured)
        return counts

    def add_paper(number):
        paper = register(world.owner, title=f"Paper {number}", venue_id=world.venue.id, pdf=pdf_file())
        done = join(paper, world.done_reviewer)
        join(paper, world.reviewer)
        actions.save_review(world.done_reviewer, done.id, REVIEW, submit=True, signed=False)
        actions.add_reply(world.owner, done.review.id, None, "Thanks")

    add_paper(1)
    before = queries()
    for number in range(2, 6):
        add_paper(number)
    assert queries() == before and max(before.values()) < 25


def test_no_page_prints_review_text(world, get):
    actions.add_reply(world.owner, world.submitted.id, None, "Private answer")
    tick(timezone.now())
    for role in ROLES:
        for name in ("tasks", "notifications", "activity", "search"):
            page = get(getattr(world, role), name, q="study")
            for secret in ("Private answer", "Unfinished thought", REVIEW["strengths"], "We test."):
                assert secret not in page, (role, name)


def test_search_finds_only_papers_the_actor_has_a_role_on(world, get):
    for role in ROLES:
        found = [p.id for p in feeds.search(getattr(world, role), "tests STUDY").papers]
        assert found == ([] if role in ("admin", "stranger") else [world.paper.id]), role
    assert "A Study of Tests" not in get(world.stranger, "search", q="study")


def test_search_covers_venues_and_people(world, get):
    hidden = make_venue(world.admin, short_name="TESTCONF Hidden", hidden=True)
    make_person("Gone Giang", is_active=False)
    results = feeds.search(world.stranger, "testconf")
    assert world.venue in results.venues and hidden not in results.venues
    assert feeds.search(world.stranger, "hoa hidden").people == [world.done_reviewer]
    assert feeds.search(world.stranger, "giang").people == []
    assert '"hidden.hoa@vinuni.edu.vn"' in get(world.stranger, "people_search", q="hoa hidden")
    for q in ("", " ", "a", "%00", "x" * 5000):
        get(world.stranger, "search", q=q)


def test_tick_command_and_health(world, client):
    assert client.get(reverse("health")).status_code == 503
    call_command("tick")
    assert client.get(reverse("health")).status_code == 200
