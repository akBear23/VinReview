"""Paper pages, consoles, profiles and suggestions, through HTTP where a page is what matters."""

from datetime import timedelta

import pytest
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core import actions, matching
from core.models import AccessLog, Grant, Paper, Person, Review, Topic
from core.obligations import Kind
from tests.conftest import REVIEW, join, make_person, pdf_file, register
from tests.test_access_matrix import lookup
from web.views_tasks import LABELS

JSON = {"Accept": "application/json"}


def browser(person: Person) -> Client:
    client = Client()
    client.force_login(person)
    return client


def page(person: Person, route: str, *args, status: int = 200, **query) -> str:
    response = browser(person).get(reverse(route, args=args), query)
    assert response.status_code == status
    return response.content.decode()


def expert(name: str, *topics: str, **fields) -> Person:
    person = make_person(name, **fields)
    person.topics.set([Topic.objects.get_or_create(name=topic)[0] for topic in topics])
    return person


def names(suggestions) -> list[str]:
    return [str(s.person) for s in suggestions]


# Suggestions


def test_shared_topics_rank_before_load(world):
    paper = register(world.owner, title="Two topics", keywords=["Testing", "Queues"])
    both = expert("Both Binh", "Testing", "Queues")
    busy = expert("Busy Bao", "Testing")
    expert("Zero Zung", "Testing")
    expert("Free Phuc", "Testing", "Cooking")
    expert("Other Ngoc", "Cooking")
    join(world.paper, busy)
    join(world.paper, both)

    suggested = matching.suggest(paper.id)
    assert names(suggested) == ["Both Binh", "Free Phuc", "Zero Zung", "Busy Bao"]
    assert [(s.shared_topics, s.load) for s in suggested] == [
        (("Queues", "Testing"), 1), (("Testing",), 0), (("Testing",), 0), (("Testing",), 1),
    ]  # fmt: skip
    assert names(matching.suggest(paper.id, limit=1)) == ["Both Binh"]


def test_people_on_the_paper_are_never_suggested(world):
    topic = Topic.objects.get(name="Testing")
    for person in Person.objects.all():
        person.topics.add(topic)
    actions.respond(world.viewer, world.participants["viewer"].id, accept=False)
    assert set(names(matching.suggest(world.paper.id))) == {"Stranger Son", "Lead Lam", "Admin An"}


def test_people_who_cannot_be_invited_are_not_suggested(world):
    expert("Gone Giang", "Testing", is_active=False)
    outsider = Person.objects.create(email="someone@example.org", name="Outside Oai")
    outsider.topics.set(Topic.objects.filter(name="Testing"))
    assert matching.suggest(world.paper.id) == []


def test_the_order_does_not_change_when_somebody_submits(world):
    paper = register(world.owner, title="Another")
    for person in (world.reviewer, world.done_reviewer):
        person.topics.set(Topic.objects.filter(name="Testing"))
    before = names(matching.suggest(paper.id))
    actions.save_review(world.reviewer, world.participants["reviewer"].id, REVIEW, submit=True, signed=False)
    assert before == names(matching.suggest(paper.id)) == ["Hidden Hoa", "Writing Vy"]


def test_load_does_not_tell_who_submitted(world):
    paper = register(world.owner, title="Another")
    for person in (world.reviewer, world.done_reviewer):
        person.topics.set(Topic.objects.filter(name="Testing"))
    assert {str(s.person): s.load for s in matching.suggest(paper.id)} == {"Writing Vy": 1, "Hidden Hoa": 1}
    Paper.objects.filter(pk=world.paper.id).update(
        draft_due=timezone.localdate() - timedelta(2), reviews_due=timezone.localdate() - timedelta(1)
    )
    assert {s.load for s in matching.suggest(paper.id)} == {0}


def test_balance_is_reviews_given_minus_reviews_owed(world):
    assert matching.balance(world.done_reviewer.id) == 1
    assert matching.balance(world.reviewer.id) == 0
    assert matching.balance(world.owner.id) == -2
    register(world.owner, title="Nobody reviews this one yet")
    assert matching.balance(world.owner.id) == -2


def test_invite_page_shows_topics_and_load_but_no_balance(world):
    expert("Fresh Phuong", "Testing")
    html = page(world.owner, "paper_invite", world.paper.id)
    assert "Fresh Phuong" in html and "0 papers" in html
    assert "balance" not in html.lower() and "owe" not in html.lower()


def test_one_bad_address_does_not_stop_the_other_invitations(world):
    response = browser(world.owner).post(
        reverse("paper_invite", args=[world.paper.id]),
        {"email": ["new.one@vinuni.edu.vn", "x@example.org", "new.two@vinuni.edu.vn"], "role": "viewer"},
    )
    said = list(get_messages(response.wsgi_request))
    assert [m.level_tag for m in said] == ["success", "error", "success"]
    assert str(said[1]).startswith("x@example.org: ")
    assert response.url == reverse("paper_invite", args=[world.paper.id])
    invited = world.paper.participants.filter(person__email__startswith="new.")
    assert {p.role for p in invited} == {"viewer"} and invited.count() == 2


# Anonymity


def author_pages(world) -> str:
    return "".join(
        page(person, route, *args)
        for person in (world.owner, world.coauthor)
        for route, args in [
            ("forum", [world.paper.id]),
            ("draft", [world.draft.id]),
            ("author_console", [world.venue.id]),
            ("profile", []),
        ]
    )


def test_an_anonymous_reviewer_is_an_alias_on_every_author_page_until_they_reveal(world):
    participant = world.participants["done_reviewer"]
    actions.add_reply(world.done_reviewer, world.submitted.id, None, "One more thing")
    pages = author_pages(world)
    assert f"Reviewer {participant.alias}" in pages and "One more thing" in pages
    assert "Hidden Hoa" not in pages and world.done_reviewer.email not in pages

    browser(world.done_reviewer).post(reverse("reveal", args=[participant.id]))
    pages = author_pages(world)
    assert "Review by Hidden Hoa" in pages and participant.alias not in pages


def test_the_people_page_names_nobody_as_the_writer_of_a_review(world):
    html = page(world.owner, "paper_people", world.paper.id)
    assert "Hidden Hoa" in html
    assert not [p.alias for p in world.participants.values() if p.alias in html]


def test_the_sign_choice_is_required_unselected_and_explains_its_limits(world):
    html = page(world.reviewer, "draft", world.draft.id)
    options = [line for line in html.splitlines() if 'name="signed"' in line]
    assert len(options) == 2 and all("required" in o and "checked" not in o for o in options)
    assert "Show my name" in options[0] and "Stay anonymous" in options[1]
    assert "The authors know whom they invited" in html
    assert "which draft version you reviewed" in html


# Forum


def test_replies_nest_in_reading_order(world):
    review = world.submitted.id
    first = actions.add_reply(world.owner, review, None, "first")
    second = actions.add_reply(world.owner, review, None, "second")
    nested = actions.add_reply(world.done_reviewer, review, first, "nested")
    response = browser(world.owner).get(reverse("forum", args=[world.paper.id]))
    replies = response.context["threads"][0]["replies"]
    assert [(r["reply"].id, r["depth"]) for r in replies] == [(first, 1), (nested, 2), (second, 1)]


def test_a_very_deep_thread_still_renders(world):
    parent = None
    for _ in range(120):
        parent = actions.add_reply(world.owner, world.submitted.id, parent, "deeper")
    assert page(world.owner, "forum", world.paper.id).count("deeper") == 120


def test_user_text_cannot_run_scripts(world):
    attack = '<script>alert(1)</script> [x](javascript:alert(2)) <img src=x onerror="alert(3)">'
    actions.add_reply(world.done_reviewer, world.submitted.id, None, attack)
    note = actions.HighlightInput(page=1, rects=[[1, 1, 2, 2]], quote=attack, body=attack)
    actions.add_highlight(world.reviewer, world.draft.id, note)
    html = page(world.owner, "forum", world.paper.id) + page(world.reviewer, "draft", world.draft.id)
    assert "alert(1)" in html
    assert "<script>alert" not in html and "<img src=x" not in html and 'href="javascript' not in html


def test_authors_see_an_unsubmitted_review_nowhere(world):
    assert "Unfinished thought" not in author_pages(world)
    assert "Unfinished thought" in page(world.reviewer, "draft", world.draft.id)


def test_invited_people_can_answer_and_see_no_draft(world):
    html = page(world.invited, "forum", world.paper.id)
    assert "We test." in html and 'name="accept" value="yes"' in html
    assert reverse("draft", args=[world.draft.id]) not in html


def test_lab_leads_see_late_reviewers_without_content(world):
    long_ago = timezone.now() - timedelta(20)
    Paper.objects.filter(pk=world.paper.id).update(
        draft_due=long_ago.date(), reviews_due=timezone.localdate() - timedelta(8)
    )
    Grant.objects.update(granted_at=long_ago)
    world.paper.participants.filter(accepted=True).update(responded_at=long_ago)
    for html in (page(world.lead, "forum", world.paper.id), page(world.lead, "lab")):
        assert "Writing Vy" in html and "1 of 2 reviews submitted" in html
        assert "Hidden Hoa" not in html and "Invited Yen" not in html
        assert "We test." not in html and reverse("draft", args=[world.draft.id]) not in html
        assert not [p.alias for p in world.participants.values() if p.alias in html]


def test_edit_menu_is_for_the_owner_of_an_open_paper(world):
    upload = reverse("paper_people", args=[world.paper.id]) + "#upload"
    assert upload in page(world.owner, "forum", world.paper.id)
    assert upload not in page(world.coauthor, "forum", world.paper.id)
    actions.close_paper(world.owner, world.paper.id)
    assert upload not in page(world.owner, "forum", world.paper.id)
    people = page(world.owner, "paper_people", world.paper.id)
    assert reverse("draft_upload", args=[world.paper.id]) not in people and "Remove" not in people
    for route in ("paper_invite", "paper_deadline"):
        page(world.owner, route, world.paper.id, status=302)


def test_uploading_leaves_out_the_people_who_were_unticked(world):
    browser(world.owner).post(
        reverse("draft_upload", args=[world.paper.id]),
        {"pdf": pdf_file(), "shown": [world.viewer.id, world.reviewer.id], "allow": [world.reviewer.id]},
    )
    readers = Grant.objects.filter(draft__paper=world.paper, draft__number=2)
    assert set(readers.values_list("person__name", flat=True)) == {"Writing Vy", "Hidden Hoa"}


def test_a_reader_left_out_of_one_version_stays_unticked_for_the_next(world):
    actions.upload_draft(world.owner, world.paper.id, pdf_file(), exclude={world.viewer.id})
    late = join(world.paper, make_person("Late Linh")).person
    html = page(world.owner, "paper_people", world.paper.id)
    ticked = {
        line.split("checked> ")[1].split(" (")[0] for line in html.split("<label>") if "checked> " in line
    }
    assert ticked == {"Writing Vy", "Hidden Hoa", str(late)} and "Viewer Viet (viewer)" in html
    everyone = page(world.owner, "paper_people", register_with_reviewer(world).id)
    assert everyone.count("checked> Writing Vy") == 1, "before the first draft everyone is ticked"


def register_with_reviewer(world) -> Paper:
    paper = register(world.owner, title="No draft yet")
    join(paper, world.reviewer)
    return paper


def test_the_invitation_says_what_the_person_is_asked_to_do(world):
    actions.invite(world.owner, world.paper.id, world.stranger.email, "viewer")
    reviewer, viewer = (page(p, "forum", world.paper.id) for p in (world.invited, world.stranger))
    assert "invited to review this paper" in reviewer and "Reviews are due" in reviewer
    assert "invited to read this paper" in viewer and "Reviews are due" not in viewer
    assert 'popovertarget="decline"' in viewer


def test_every_change_is_confirmed(world):
    paper, participants = world.paper.id, world.participants
    later = str(world.paper.deadline + timedelta(7))
    days = {"request": 28, "draft": 10, "review": 5}
    password = {"new_password1": "another long secret", "new_password2": "another long secret"}
    for person, route, args, data, said in [
        (world.invited, "respond", [participants["invited"].id], {"accept": "yes"}, "You accepted"),
        (world.invited, "respond", [participants["invited"].id], {"accept": "no"}, "You withdrew"),
        (world.owner, "draft_upload", [paper], {"pdf": pdf_file()}, "is uploaded"),
        (world.owner, "paper_deadline", [paper], {"deadline": later}, "The deadline of this paper is"),
        (world.lead, "lab_schedule", [world.lab.id], days, "is saved"),
        (world.lead, "lab_quota", [world.owner.id], {"n": 1}, "is saved"),
        (world.lead, "security", [], password | {"old_password": "correct horse battery"}, "is changed"),
    ]:
        response = browser(person).post(reverse(route, args=args), data)
        assert [m.level_tag for m in get_messages(response.wsgi_request)] == ["success"], route
        assert said in str(list(get_messages(response.wsgi_request))[0])
    actions.invite(world.owner, paper, world.stranger.email, "reviewer")
    guest = world.paper.participants.get(person=world.stranger)
    response = browser(world.stranger).post(reverse("respond", args=[guest.id]), {"accept": "no"})
    assert "You declined" in str(list(get_messages(response.wsgi_request))[0])


def test_the_owner_is_warned_when_the_paper_ends_after_its_venue_closes(world):
    assert "closes on" not in page(world.owner, "forum", world.paper.id)
    later = world.paper.deadline + timedelta(3)
    warning = f"TESTCONF 2030 closes, on {world.paper.deadline:%d %b %Y}"
    assert warning in page(world.owner, "paper_deadline", world.paper.id, deadline=str(later))
    assert warning not in page(
        world.owner, "paper_deadline", world.paper.id, deadline=str(world.paper.deadline)
    )
    actions.change_deadline(world.owner, world.paper.id, later)
    warning = f"TESTCONF 2030 closes on {world.paper.deadline:%d %b %Y}"
    assert warning in page(world.owner, "forum", world.paper.id)
    assert "closes on" not in page(world.coauthor, "forum", world.paper.id)


def test_deadline_page_previews_and_never_crashes_on_bad_dates(world):
    later = world.paper.deadline + timedelta(7)
    response = browser(world.owner).get(
        reverse("paper_deadline", args=[world.paper.id]), {"deadline": later.isoformat()}
    )
    assert response.context["dates"].draft_due == world.paper.draft_due + timedelta(7)
    world.paper.refresh_from_db()
    assert world.paper.deadline != later
    for bad in ("", "soon", "2001-01-01"):
        assert "Use these dates" not in page(world.owner, "paper_deadline", world.paper.id, deadline=bad)


# Draft and review


def test_the_draft_page_opens_no_pdf_and_the_file_logs_one_line(world):
    client = browser(world.reviewer)
    opens = AccessLog.objects.filter(action="open_pdf")
    client.get(reverse("draft", args=[world.draft.id]))
    assert opens.count() == 0
    b"".join(client.get(reverse("draft_file", args=[world.draft.id])))
    assert opens.count() == 1


def test_review_errors_come_back_by_field_and_nothing_is_submitted(world):
    client, url = browser(world.reviewer), reverse("review", args=[world.participants["reviewer"].id])
    missing = client.post(url, {"summary": "S", "action": "submit", "signed": "no"}, headers=JSON)
    assert missing.status_code == 400
    assert missing.json()["fields"].keys() == {"strengths", "weaknesses", "rating", "confidence"}
    unsigned = client.post(url, REVIEW | {"action": "submit"}, headers=JSON)
    assert unsigned.json()["fields"].keys() == {"signed"}
    assert client.post(url, {"summary": "Half"}, headers=JSON).status_code == 200
    review = Review.objects.get(participant=world.participants["reviewer"])
    assert review.submitted_at is None and review.answers == {"summary": "Half"}
    assert client.post(url, REVIEW | {"action": "submit", "signed": "no"}, headers=JSON).status_code == 200
    review.refresh_from_db()
    assert review.submitted_at and review.signed is False
    again = client.post(url, REVIEW, headers=JSON)
    assert again.status_code == 400 and again.json()["fields"] == {}


# Consoles


def test_consoles_hold_only_their_own_venue_and_role(world):
    register(world.owner, title="Elsewhere entirely")
    here, other = (
        page(world.owner, "author_console", world.venue.id),
        page(world.owner, "other_author_console"),
    )
    assert "A Study of Tests" in here and "Elsewhere entirely" not in here
    assert "Elsewhere entirely" in other and "A Study of Tests" not in other
    assert "1 of 2 reviews submitted" in here and "Average Rating:</strong> 4.00" in here
    assert "A Study of Tests" not in page(world.owner, "reviewer_console", world.venue.id)
    assert "Submitted" in page(world.done_reviewer, "reviewer_console", world.venue.id)
    assert "A Study of Tests" not in page(world.stranger, "reviewer_console", world.venue.id)


def test_task_tabs_and_next_steps_show_what_each_side_owes(world):
    def console(person, route):
        return browser(person).get(reverse(route, args=[world.venue.id])).context

    author = console(world.owner, "author_console")
    assert [(t["label"], t["done_at"] is None) for t in author["tasks"]] == [
        (LABELS[Kind.SUBMIT], True), (LABELS[Kind.FIND_REVIEWERS], False), (LABELS[Kind.UPLOAD], False),
    ]  # fmt: skip
    submit = author["rows"][0]["next"]
    assert submit["due"] == world.paper.deadline and not submit["late"]
    assert submit["url"] == reverse("forum", args=[world.paper.id]) + "#close"

    writing = console(world.reviewer, "reviewer_console")["rows"][0]["next"]
    assert writing["label"] == LABELS[Kind.REVIEW]
    assert writing["url"] == reverse("draft", args=[world.draft.id])
    assert console(world.done_reviewer, "reviewer_console")["rows"][0]["next"] is None
    assert console(world.invited, "reviewer_console")["rows"][0]["next"]["label"] == LABELS[Kind.ANSWER]


# Profiles and labs


def test_profile_edit_saves_and_rejects_unsafe_links(world):
    client, url = browser(world.owner), reverse("profile_edit")
    fields = {"name": "Owner Renamed", "lab": world.lab.id, "topics": "Testing, Graphs"}
    rejected = client.post(url, fields | {"homepage": "javascript:alert(1)"})
    assert rejected.status_code == 200 and b"Graphs" in rejected.content
    assert client.post(url, fields | {"homepage": "https://example.org"}).url == reverse("profile")
    html = page(world.owner, "profile")
    assert "Owner Renamed" in html and "Graphs" in html and "https://example.org" in html
    assert "A Study of Tests" in html and "You owe 2 reviews" in html


def test_other_people_see_neither_papers_nor_balance_on_a_profile(world):
    for viewer in (world.stranger, world.coauthor, world.lead):
        html = page(viewer, "person", world.owner.id)
        assert "Owner Oanh" in html
        assert "A Study of Tests" not in html and "owe" not in html.lower()


def test_lab_page_changes_schedule_and_quota(world):
    client = browser(world.lead)
    days = {"request": 28, "draft": 10, "review": 5}
    client.post(reverse("lab_schedule", args=[world.lab.id]), days)
    client.post(reverse("lab_quota", args=[world.owner.id]), {"n": 1})
    html = page(world.lead, "lab")
    assert 'name="request" min="1" max="365" value="28"' in html
    world.owner.refresh_from_db()
    assert world.owner.give_per_paper == 1


# Input no database column can hold


@pytest.mark.parametrize(
    "role, route, args, data",
    [
        ("owner", "paper_invite", "paper.id", {"email": "Nul \0 <n@vinuni.edu.vn>", "role": "viewer"}),
        ("done_reviewer", "reply", "submitted.id", {"body": "nul \0"}),
        ("owner", "profile_edit", None, {"name": "Owner", "topics": "a\0b"}),
        ("lead", "lab_schedule", "lab.id", {"request": 40_000, "draft": 14, "review": 7}),
        ("lead", "lab_schedule", "lab.id", {"request": 7, "draft": 14, "review": 21}),
    ],
)
def test_text_and_numbers_that_cannot_be_stored_are_refused(world, role, route, args, data):
    url = reverse(route, args=[lookup(world, args)] if args else [])
    response = browser(getattr(world, role)).post(url, data)
    refusals = [str(m) for m in get_messages(response.wsgi_request) if m.level_tag == "error"]
    assert response.status_code == 302 and refusals and "<=" not in refusals[0]


@pytest.mark.parametrize("route, args, query", [
    ("people_search", [], {"q": "\0\0"}), ("venues", [], {"area": "\0"}), ("venue_series", ["a\0"], {}),
])  # fmt: skip
def test_a_nul_in_an_address_is_a_bad_request(world, route, args, query):
    assert browser(world.owner).get(reverse(route, args=args), query).status_code == 400


@pytest.mark.parametrize("body", [
    '{"page": 1, "rects": [], "quote": "", "body": "\\u0000"}',
    '{"page": 1, "rects": [], "quote": "\\ud800", "body": "x"}',
    '{"page": 1, "rects": [[0, 0, 1, 1]], "quote": "", "body": null}',
    '{"page": 1, "rects": [[0, 0, 1, 1%s]], "quote": "", "body": "x"}' % ("0" * 400),
    "[" * 100_000,
])  # fmt: skip
def test_hostile_highlight_json_is_refused(world, body):
    url = reverse("highlight_add", args=[world.draft.id])
    response = browser(world.reviewer).post(url, body, content_type="application/json", headers=JSON)
    assert response.status_code == 400 and response.json()["errors"]


def test_people_outside_the_allowed_domains_are_known_only_to_their_own_papers(world):
    actions.set_coauthors(world.owner, world.paper.id, ["Outside Oai <oai@example.org>"])
    outsider = Person.objects.get(email="oai@example.org")
    assert page(world.stranger, "people_search", q="Oai") == '{"people": []}'
    assert "Outside Oai" not in page(world.stranger, "search", q="Oai")
    page(world.stranger, "person", outsider.id, status=404)
    assert "Outside Oai" in page(world.owner, "forum", world.paper.id)
