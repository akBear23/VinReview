from dataclasses import asdict
from datetime import timedelta

import pytest
from django.db import ProgrammingError, transaction
from django.utils import timezone

from core import actions, gate
from core.models import AccessLog, Paper, Participant
from core.obligations import obligations
from tests.conftest import PDF, REVIEW, join, make_person, pdf_file, register

IP = "10.0.0.7"


def view(world, role, **options):
    return gate.view_paper(getattr(world, role), world.paper.id, IP, **options)


def test_owner_sees_everything_that_was_submitted(world):
    seen = view(world, "owner")
    assert seen.abstract == "We test." and seen.authors == ("Owner Oanh", "Coauthor Chi")
    assert [d.number for d in seen.drafts] == [1]
    assert [r.id for r in seen.reviews] == [world.submitted.id]
    assert (seen.reviews_submitted, seen.reviews_expected) == (1, 2)
    assert {p.name: p.state for p in seen.people} == {
        "Writing Vy": "accepted",
        "Hidden Hoa": "accepted",
        "Viewer Viet": "accepted",
        "Invited Yen": "invited",
    }
    assert seen.can_manage and seen.late_reviewers == ()


def test_coauthor_reads_but_does_not_manage(world):
    seen = view(world, "coauthor")
    assert seen.drafts and seen.reviews and seen.access_log is not None
    assert not seen.can_manage and seen.people == ()


def test_unsubmitted_review_and_highlights_stay_with_the_reviewer(world):
    assert "Unfinished thought" not in repr(view(world, "owner"))
    own = view(world, "reviewer").reviews
    assert [(r.mine, r.submitted_at, r.highlights[0].body) for r in own] == [
        (True, None, "Unfinished thought")
    ]


def test_reviewers_do_not_see_each_other(world):
    seen = view(world, "reviewer")
    assert world.submitted.id not in {r.id for r in seen.reviews}
    assert seen.people == () and seen.reviews_submitted is None


def test_invited_person_sees_the_brief_only(world):
    seen = view(world, "invited")
    assert seen.abstract and seen.authors and seen.participant_id == world.participants["invited"].id
    assert seen.drafts == () and seen.reviews == () and seen.people == () and seen.access_log == ()


def test_viewer_opens_drafts_but_reads_no_review(world):
    seen = view(world, "viewer")
    assert seen.drafts and seen.reviews == ()


def test_a_lab_lead_gets_no_names_while_nobody_is_late(world):
    assert view(world, "lead").late_reviewers == ()


def test_lab_lead_sees_title_dates_and_who_is_late(world):
    Paper.objects.filter(pk=world.paper.id).update(
        draft_due=timezone.localdate() - timedelta(9), reviews_due=timezone.localdate() - timedelta(8)
    )
    Participant.objects.filter(Participant.ACTIVE, paper=world.paper).update(
        invited_at=timezone.now() - timedelta(20), responded_at=timezone.now() - timedelta(20)
    )
    world.draft.grants.update(granted_at=timezone.now() - timedelta(20))
    seen = view(world, "lead")
    assert seen.title == "A Study of Tests" and seen.dates.deadline == world.paper.deadline
    assert [late.name for late in seen.late_reviewers] == ["Writing Vy"]
    assert (seen.reviews_submitted, seen.reviews_expected) == (1, 2)
    assert seen.abstract == "" and seen.authors == () and seen.drafts == () and seen.reviews == ()


def test_lists_hold_only_papers_the_actor_has_a_role_on(world):
    register(make_person("Other Ong", lab=world.lab), title="Someone else's paper")
    assert [(p.id, p.role) for p in gate.visible_papers(world.viewer)] == [(world.paper.id, "viewer")]
    assert gate.visible_papers(world.stranger) == [] and gate.visible_papers(world.admin) == []


def test_closing_ends_access_for_everyone_but_the_authors(world):
    actions.close_paper(world.owner, world.paper.id)
    assert view(world, "coauthor").reviews
    for role in ("reviewer", "done_reviewer", "viewer", "invited"):
        with pytest.raises(gate.NotFound):
            view(world, role)


# Access log


def test_opening_a_pdf_returns_the_file_and_logs_one_line(world):
    before = AccessLog.objects.count()
    with gate.open_pdf(world.viewer, world.draft.id, IP) as pdf:
        assert pdf.read() == PDF
    line = AccessLog.objects.first()
    assert AccessLog.objects.count() == before + 1
    assert (line.actor, line.draft, line.action, line.allowed, line.ip) == (
        world.viewer, world.draft, "open_pdf", True, IP,
    )  # fmt: skip


def test_denied_open_is_logged_and_looks_like_a_missing_draft(world):
    with pytest.raises(gate.NotFound):
        gate.open_pdf(world.stranger, world.draft.id, IP)
    line = AccessLog.objects.first()
    assert (line.actor, line.draft, line.allowed) == (world.stranger, world.draft, False)
    with pytest.raises(gate.NotFound):
        gate.open_pdf(world.stranger, 10**9, IP)


def test_no_pdf_without_a_log_line(world):
    with pytest.raises(ValueError, match="not an address"):
        gate.open_pdf(world.owner, world.draft.id, "not an address")


def test_reading_reviews_is_logged_but_authors_cannot_see_that(world):
    view(world, "done_reviewer")
    assert AccessLog.objects.filter(actor=world.done_reviewer, action="read_reviews").count() == 1
    view(world, "coauthor", discussion=False)
    assert not AccessLog.objects.filter(actor=world.coauthor).exists()
    assert view(world, "owner").access_log == ()


def test_the_app_role_can_only_add_to_the_access_log(world):
    view(world, "owner")
    line = AccessLog.objects.get()
    for change in (lambda: AccessLog.objects.update(allowed=False), line.delete):
        with pytest.raises(ProgrammingError, match="permission denied"), transaction.atomic():
            change()
    assert Paper.objects.update(title="Changed") == 1


# Anonymity


def everything_authors_see(world) -> str:
    seen = [asdict(view(world, role)) for role in ("owner", "coauthor")]
    for part in seen:
        part.pop("people")
        part.pop("access_log")
    return repr(seen)


def test_anonymous_reviewer_is_an_alias_to_the_authors(world):
    alias = world.participants["done_reviewer"].alias
    actions.add_reply(world.done_reviewer, world.submitted.id, None, "One more thing")
    actions.add_reply(world.owner, world.submitted.id, None, "Thank you")
    review = view(world, "owner").reviews[0]
    assert review.by == f"Reviewer {alias}" and review.signed is None
    assert [reply.by for reply in review.replies] == [f"Reviewer {alias}", "Authors"]
    seen = everything_authors_see(world)
    assert "Hidden" not in seen and world.done_reviewer.email not in seen


def test_invitation_list_never_links_a_name_to_an_alias(world):
    people = repr(view(world, "owner").people)
    assert "Hidden Hoa" in people
    assert not [p.alias for p in world.participants.values() if p.alias in people]


def test_signature_depends_on_the_viewer(world):
    participant = world.participants["done_reviewer"]
    alias = f"Reviewer {participant.alias}"
    names = {
        role: gate.signature(participant.id, getattr(world, role))
        for role in ("owner", "coauthor", "reviewer", "stranger", "admin", "lead", "done_reviewer")
    }
    assert names == {
        "owner": alias,
        "coauthor": alias,
        "reviewer": alias,
        "stranger": alias,
        "admin": alias,
        "lead": alias,
        "done_reviewer": "Hidden Hoa",
    }
    assert gate.signature(world.participants["reviewer"].id, world.lead) == "Writing Vy"


def test_a_lab_lead_who_is_an_author_gets_the_alias(world):
    actions.set_coauthors(world.owner, world.paper.id, [world.lead.email])
    participant = world.participants["done_reviewer"]
    assert gate.signature(participant.id, world.lead) == f"Reviewer {participant.alias}"
    assert view(world, "lead").late_reviewers == ()


@pytest.mark.parametrize("leave", ["withdraw", "remove"])
def test_totals_and_dates_do_not_tell_whose_review_is_in(world, leave):
    """Whichever of the two reviewers leaves, the owner gets the same numbers, duties and dates."""
    actions.respond(world.invited, world.participants["invited"].id, accept=False)
    today = timezone.localdate()

    def after(role):
        participant = world.participants[role]
        with transaction.atomic():
            if leave == "withdraw":
                actions.respond(getattr(world, role), participant.id, accept=False)
            else:
                actions.remove(world.owner, participant.id)
            seen = view(world, "owner")
            duties = [(o.kind, o.due, o.done_at) for o in obligations(today, world.owner.id)]
            dates = actions.preview_deadline(world.owner, world.paper.id, today + timedelta(5))
            transaction.set_rollback(True)
        return seen.reviews_submitted, seen.reviews_expected, duties, dates

    assert after("done_reviewer") == after("reviewer")


def test_revealing_shows_the_name_to_the_authors(world):
    actions.reveal_identity(world.done_reviewer, world.participants["done_reviewer"].id)
    assert view(world, "owner").reviews[0].by == "Hidden Hoa"


def test_an_unsubmitted_reviewer_is_an_alias(world):
    participant = world.participants["reviewer"]
    assert gate.signature(participant.id, world.owner) == f"Reviewer {participant.alias}"


def test_submitted_review_shows_answers_and_scores(world):
    review = view(world, "owner").reviews[0]
    assert review.scores == {"Rating": 4, "Confidence": 3}
    assert {a.label: a.text for a in review.answers}["Rating"] == "4: Minor work needed"


# Access per draft version


def test_new_version_goes_to_everyone_but_the_excluded(world):
    second = actions.upload_draft(
        world.owner, world.paper.id, pdf_file(PDF + b"2"), exclude={world.viewer.id}
    )
    late = join(world.paper, make_person("Late Linh")).person
    gate.open_pdf(world.reviewer, second, IP).close()
    gate.open_pdf(late, second, IP).close()
    for person, draft_id in [(world.viewer, second), (late, world.draft.id)]:
        with pytest.raises(gate.NotFound):
            gate.open_pdf(person, draft_id, IP)
    gate.open_pdf(world.viewer, world.draft.id, IP).close()


def test_the_owner_can_take_access_away_and_give_it_back(world):
    actions.set_access(world.owner, world.draft.id, world.viewer.id, False)
    with pytest.raises(gate.NotFound):
        gate.open_pdf(world.viewer, world.draft.id, IP)
    actions.set_access(world.owner, world.draft.id, world.viewer.id, True)
    gate.open_pdf(world.viewer, world.draft.id, IP).close()


@pytest.mark.parametrize("leave", ["withdraw", "remove"])
def test_leaving_ends_access_at_once_and_keeps_the_submitted_review(world, leave):
    participant = world.participants["done_reviewer"]
    if leave == "withdraw":
        actions.respond(world.done_reviewer, participant.id, accept=False)
    else:
        actions.remove(world.owner, participant.id)
    with pytest.raises(gate.NotFound):
        gate.open_pdf(world.done_reviewer, world.draft.id, IP)
    assert view(world, "owner").reviews[0].scores["Rating"] == REVIEW["rating"]
