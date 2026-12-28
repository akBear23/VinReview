import re
from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from core import actions
from core.models import Paper, Topic, Venue, VenueForm
from tests.conftest import join, make_person, make_venue, pdf_file, register

ANSWERS = {"title": "Queues", "abstract": "We *test* $n^2$.", "keywords": "Testing, Queues"}


@pytest.fixture
def owner(world, client):
    client.force_login(world.owner)
    return world.owner


def page(client, route, *args, **query) -> str:
    response = client.get(reverse(route, args=args), query)
    assert response.status_code == 200
    return response.content.decode()


def venue_with_question(admin, label: str, **fields) -> Venue:
    schema = [
        {"name": "track", "label": label, "kind": "choice", "options": [{"value": "L", "label": "Long"}]}
    ]
    form = VenueForm.objects.create(kind="submission", series=label, fields=schema)
    return make_venue(admin, submission_form_id=form.id, **{"series": label, "short_name": label} | fields)


# Home and lists


def test_home_links_each_console_once_and_only_open_venues(world, client):
    register(world.owner, venue_id=world.venue.id)
    register(world.owner)
    make_venue(world.admin, days_left=-3, short_name="PASTCONF", series="PASTCONF")
    make_venue(world.admin, short_name="SECRETCONF", series="SECRETCONF", hidden=True)
    client.force_login(world.owner)
    html = page(client, "home")
    assert html.count(reverse("author_console", args=[world.venue.id])) == 1
    assert reverse("other_author_console") in html and "reviewer" not in html.lower().split("all venues")[0]
    open_section = html.split("Open for Submissions")[1].split("All Venues")[0]
    assert "TESTCONF 2030" in open_section and "PASTCONF" not in open_section
    assert reverse("venue_series", args=["PASTCONF"]) in html and "SECRETCONF" not in html

    client.force_login(world.invited)
    assert reverse("reviewer_console", args=[world.venue.id]) in page(client, "home")
    client.force_login(world.viewer)
    assert reverse("forum", args=[world.paper.id]) in page(client, "home")
    client.force_login(world.stranger)
    assert "You have no papers or reviews yet" in page(client, "home")


def test_home_says_where_closed_papers_went(world, client, owner):
    actions.close_paper(owner, world.paper.id)
    html = page(client, "home")
    assert "no papers or reviews yet" not in html and "Your closed papers are in" in html


def test_home_shows_nine_open_venues_and_a_link_to_the_rest(world, client, owner):
    for number in range(12):
        make_venue(world.admin, days_left=5 + number, short_name=f"CONF-{number:02}")
    html = page(client, "home")
    assert "CONF-08" in html and "CONF-09" not in html
    assert "Show all 13 venues" in html


def test_only_administrators_are_told_that_the_sync_is_late(world, client):
    old = timezone.now() - timedelta(days=3)
    Venue.objects.filter(pk=world.venue.pk).update(source="ccfddl", synced_at=old)
    for person, told in ((world.admin, True), (world.owner, False)):
        client.force_login(person)
        assert ("Deadlines from ccfddl were last updated" in page(client, "home")) == told


def test_list_filters_and_series_page_groups_years(world, client, owner):
    make_venue(world.admin, short_name="SYSCONF 2030", series="SYSCONF", area="Systems")
    assert "SYSCONF 2030" in page(client, "venues") and "TESTCONF 2030" in page(client, "venues")
    for query in ({"q": "sysconf"}, {"area": "Systems"}):
        html = page(client, "venues", **query)
        assert "SYSCONF 2030" in html and "TESTCONF 2030" not in html
    assert "No open venues match" in page(client, "venues", q="nothing")
    assert "SYSCONF 2030" in page(client, "venue_series", "SYSCONF")
    assert client.get(reverse("venue_series", args=["NOPE"])).status_code == 404


# Venue page


def test_venue_page_says_what_it_is_and_shows_the_schedule(world, client, owner):
    html = page(client, "venue", world.venue.id)
    assert "This is not a conference submission" in html
    assert "Visible only to" in html and "Reviewers you invite" in html
    due = timezone.localdate() + timedelta(40 - 14)
    assert f"draft {due:%d %b %Y}" in html and "Short schedule" not in html
    close = make_venue(world.admin, days_left=9)
    assert "Short schedule" in page(client, "venue", close.id)


def test_venue_page_never_shows_other_peoples_papers(world, client):
    for person, sees in (
        (world.owner, True),
        (world.invited, True),
        (world.stranger, False),
        (world.admin, False),
    ):
        client.force_login(person)
        assert ("A Study of Tests" in page(client, "venue", world.venue.id)) == sees


def test_the_owner_never_learns_an_anonymous_reviewer_from_a_venue_page(world, client, owner):
    for html in (page(client, "home"), page(client, "venue", world.venue.id)):
        assert world.done_reviewer.name not in html


def test_a_hidden_venue_opens_only_for_people_with_a_paper_there(world, client):
    Venue.objects.filter(pk=world.venue.pk).update(hidden=True)
    for person, status in ((world.owner, 200), (world.admin, 200), (world.stranger, 404)):
        client.force_login(person)
        response = client.get(reverse("venue", args=[world.venue.id]))
        assert response.status_code == status
        assert b"Submit for internal review" not in response.content


def test_each_venue_asks_its_own_questions(world, client, owner):
    long, area = (venue_with_question(world.admin, label) for label in ("Paper length", "Subject area"))
    assert "Paper length" in page(client, "venue", long.id)
    html = page(client, "venue", area.id)
    assert "Subject area" in html and "Paper length" not in html


def test_topics_added_later_are_suggested_too(world, client, owner):
    assert "Fresh topic" not in page(client, "venue", world.venue.id)
    Topic.objects.create(name="Fresh topic")
    assert "Fresh topic" in page(client, "venue", world.venue.id)


# Submitting


def test_submitting_registers_the_paper_with_the_venues_deadline(world, client, owner):
    venue = venue_with_question(world.admin, "Track", days_left=30)
    post = ANSWERS | {"extra-track": "L", "coauthors": ["new.person@example.org"], "pdf": pdf_file()}
    response = client.post(reverse("venue", args=[venue.id]), post | {"deadline": "2099-01-01"})
    paper = Paper.objects.latest("id")
    assert response.url == reverse("forum", args=[paper.id])
    assert (paper.owner, paper.venue, paper.deadline) == (owner, venue, venue.deadline)
    assert (paper.title, paper.extra) == ("Queues", {"track": "L"})
    assert set(paper.topics.values_list("name", flat=True)) == {"Testing", "Queues"}
    assert paper.participants.filter(role="author").count() == 2 and paper.drafts.count() == 1


def test_questions_and_pdf_are_optional(world, client, owner):
    venue = venue_with_question(world.admin, "Track")
    client.post(reverse("venue", args=[venue.id]), ANSWERS)
    paper = Paper.objects.latest("id")
    assert paper.venue == venue and paper.extra == {} and not paper.drafts.exists()


@pytest.mark.parametrize(
    "change, message",
    [
        ({"title": ""}, "This field is required"),
        ({"keywords": " , "}, "This field is required"),
        ({"coauthors": ["nobody"]}, "nobody is not an email address"),
        ({"pdf": lambda: pdf_file(b"MZ not a pdf")}, "This file is not a PDF"),
        ({"extra-track": "forged"}, "forged is not one of the available choices"),
    ],
)
def test_a_mistake_keeps_the_form_open_with_what_was_typed(world, client, owner, change, message):
    venue = venue_with_question(world.admin, "Track")
    before = Paper.objects.count()
    post = ANSWERS | {name: value() if callable(value) else value for name, value in change.items()}
    html = client.post(reverse("venue", args=[venue.id]), post).content.decode()
    assert message in html and "We *test* $n^2$." in html
    assert '<details class="form-panel submission" open>' in html
    assert ("choose the PDF again" in html) == ("pdf" in change)
    assert Paper.objects.count() == before


def test_a_closed_venue_takes_no_papers(world, client, owner):
    before = Paper.objects.count()
    venue = make_venue(world.admin, days_left=0)
    Venue.objects.filter(pk=venue.pk).update(cutoff_utc=timezone.now() - timedelta(minutes=1))
    assert "no longer takes papers" in page(client, "venue", venue.id)
    response = client.post(reverse("venue", args=[venue.id]), ANSWERS)
    assert "no longer takes papers" in str(list(get_messages(response.wsgi_request))[0])
    assert Paper.objects.count() == before


def test_without_a_lab_the_form_sends_you_to_your_profile(world, client):
    client.force_login(make_person("No Lab"))
    html = page(client, "venue", world.venue.id)
    assert reverse("profile_edit") in html.split("This is not a conference submission")[1]
    assert 'name="title"' not in html


def test_choosing_a_lab_leads_back_to_the_form_with_its_deadline(world, client):
    client.force_login(make_person("No Lab"))
    form = reverse("paper_new") + f"?deadline={timezone.localdate() + timedelta(50)}"
    link = re.search(rf'href="({reverse("profile_edit")}[^"]*)"', client.get(form).content.decode())[1]
    saved = client.post(link, {"name": "No Lab", "lab": world.lab.id})
    assert saved.url == form and 'name="title"' in client.get(form).content.decode()
    elsewhere = reverse("profile_edit") + "?next=https://example.org/"
    assert client.post(elsewhere, {"name": "No Lab", "lab": world.lab.id}).url == reverse("profile")


def test_with_no_labs_the_form_says_whom_to_ask(db, client):
    admin = make_person("Admin An", is_admin=True)
    client.force_login(admin)
    html = page(client, "venue", make_venue(admin).id)
    assert "an administrator to add your lab" in html and reverse("profile_edit") not in html


def test_a_venue_that_is_not_listed_asks_for_its_deadline_first(world, client, owner):
    assert 'name="title"' not in page(client, "paper_new")
    deadline = timezone.localdate() + timedelta(50)
    html = page(client, "paper_new", deadline=deadline.isoformat())
    assert 'name="title"' in html and f"submit {deadline:%d %b %Y}" in html
    client.post(reverse("paper_new"), ANSWERS | {"deadline": deadline.isoformat()})
    paper = Paper.objects.latest("id")
    assert (paper.title, paper.venue, paper.deadline) == ("Queues", None, deadline)


@pytest.mark.parametrize("deadline", ["2020-01-01", "soon", ""])
def test_an_unusable_deadline_is_refused(world, client, owner, deadline):
    before = Paper.objects.count()
    html = client.post(reverse("paper_new"), ANSWERS | {"deadline": deadline}).content.decode()
    assert 'class="field-error"' in html and Paper.objects.count() == before


def test_reviewing_for_a_venue_does_not_reveal_its_other_papers(world, client):
    other = register(
        make_person("Other Oai", lab=world.lab), venue_id=world.venue.id, title="Somebody else's work"
    )
    join(other, world.viewer)
    client.force_login(world.reviewer)
    assert "Somebody else" not in page(client, "venue", world.venue.id)
