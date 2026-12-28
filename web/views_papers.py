"""Papers, drafts, reviews, consoles, profiles and labs."""

import json
from statistics import mean

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core import actions, forms_engine, gate, matching, schedule
from core.gate import RULES, Can, PaperView, Role
from core.models import Person, Venue
from core.obligations import Kind, is_late
from web.forms import DeadlineForm, integer
from web.forms_papers import ProfileForm, ReplyForm, UploadForm
from web.navigation import back, console, go
from web.views_tasks import task_list

_date = forms.DateField().clean

AUTHORS = (Role.OWNER, Role.COAUTHOR)
AUTHOR_TASKS = {Kind.FIND_REVIEWERS, Kind.UPLOAD, Kind.SUBMIT}
REVIEWER_TASKS = {Kind.ANSWER, Kind.REVIEW}
MAX_REPLY_DEPTH = 5


# Consoles


def _console(request, venue_id, template: str, roles: tuple[Role, ...], kinds: set[Kind]):
    venue = get_object_or_404(Venue, pk=venue_id) if venue_id else None
    # Consoles show scores, so building them counts as reading the reviews.
    papers = [
        gate.view_paper(request.user, header.id, request.ip)
        for header in gate.visible_papers(request.user)
        if header.venue_id == venue_id and header.role in roles
    ]
    tasks = task_list(request.user, papers, kinds)
    rows = [
        {
            "paper": paper,
            "stage": _stage(paper),
            "averages": _averages(paper),
            "mine": _mine(paper),
            "next": next((t for t in tasks if t["paper"] is paper and not t["done_at"]), None),
        }
        for paper in papers
    ]
    return render(request, template, {"venue": venue, "rows": rows, "tasks": tasks})


def _stage(paper: PaperView) -> str:
    """An author's one-word answer to "where is this paper?"."""
    if paper.closed_at:
        return "Closed"
    if paper.dates.deadline < timezone.localdate():
        return "Deadline passed"
    if not paper.drafts:
        return "Waiting for draft"
    if not paper.reviews_expected:
        return "Finding reviewers"
    return "In review" if paper.reviews_submitted < paper.reviews_expected else "Reviewed"


def _averages(paper: PaperView) -> list[dict]:
    values: dict[str, list[int]] = {}
    for review in paper.reviews:
        for label, score in review.scores.items():
            values.setdefault(label, []).append(score)
    return [{"label": k, "mean": mean(v), "min": min(v), "max": max(v)} for k, v in values.items()]


def _mine(paper: PaperView) -> gate.ReviewView | None:
    return next((review for review in paper.reviews if review.mine), None)


@require_GET
def author_console(request, venue_id=None):
    return _console(request, venue_id, "papers/author_console.html", AUTHORS, AUTHOR_TASKS)


@require_GET
def reviewer_console(request, venue_id=None):
    roles = (Role.REVIEWER, Role.INVITED)
    return _console(request, venue_id, "papers/reviewer_console.html", roles, REVIEWER_TASKS)


# Paper pages


def _paper_page(request, view: PaperView, template: str, **context):
    """Any page under the paper's own header."""
    rules = RULES[view.role]
    changed = max([view.registered_at, *(draft.uploaded_at for draft in view.drafts)])
    return render(
        request,
        template,
        {
            "view": view,
            "back": _back_link(view),
            "changed": changed,
            "timeline": _timeline(view),
            "mine": _mine(view),
            "sees_people": Can.SEE_PEOPLE in rules,
            "sees_log": Can.SEE_LOG in rules,
            **context,
        },
    )


def _back_link(view: PaperView) -> dict:
    if view.role is Role.LAB_LEAD:
        return {"url": reverse("lab"), "label": "Lab Console"}
    if found := console(view):
        side, url = found
        return {"url": url, "label": f"{side} Console"}
    return {"url": reverse("home"), "label": "Homepage"}


def _timeline(view: PaperView) -> list[dict]:
    """The four steps. Only authors get a "current" one: the others do not see every step's state."""
    mine = _mine(view)
    if view.role is Role.REVIEWER:
        reviewed = bool(mine and mine.submitted_at)
    else:
        reviewed = bool(view.reviews_expected) and view.reviews_submitted >= view.reviews_expected
    steps = [
        ("Registered", timezone.localdate(view.registered_at), True),
        ("Draft", view.dates.draft_due, bool(view.drafts or view.reviews_submitted)),
        ("Reviews", view.my_review_due or view.dates.reviews_due, reviewed),
        ("Submit", view.dates.deadline, view.dates.deadline < timezone.localdate()),
    ]
    current = next((name for name, _, done in steps if not done), None) if view.role in AUTHORS else None
    return [
        {"name": name, "day": day, "state": "done" if done else "current" if name == current else "todo"}
        for name, day, done in steps
    ]


def _threads(view: PaperView) -> list[dict]:
    """Each review with its replies in reading order. Indentation stops at MAX_REPLY_DEPTH."""
    threads = []
    for review in view.reviews:
        paths: dict[int | None, tuple[int, ...]] = {None: ()}
        for reply in review.replies:
            paths[reply.id] = (*paths[reply.parent_id], reply.id)
        ordered = sorted(review.replies, key=lambda reply: paths[reply.id])
        threads.append(
            {
                "review": review,
                "form": ReplyForm(auto_id=f"review-{review.id}-%s"),
                "replies": [
                    {
                        "reply": reply,
                        "depth": min(len(paths[reply.id]), MAX_REPLY_DEPTH),
                        "form": ReplyForm(auto_id=f"reply-{reply.id}-%s"),
                    }
                    for reply in ordered
                ],
            }
        )
    return threads


@require_GET
def forum(request, paper_id):
    view = gate.view_paper(request.user, paper_id, request.ip)
    openable = {draft.id for draft in view.drafts}
    return _paper_page(request, view, "papers/forum.html", threads=_threads(view), openable=openable)


@require_GET
def people(request, paper_id):
    gate.authorize(request.user, paper_id, Can.SEE_PEOPLE, "view_people", request.ip)
    view = gate.view_paper(request.user, paper_id, request.ip, discussion=False)
    others = [email for email in view.author_emails if email != request.user.email]
    return _paper_page(
        request,
        view,
        "papers/people.html",
        coauthor_emails=others,
        readers=[p for p in view.people if p.state == "accepted"],
        upload=UploadForm(),
    )


@require_GET
def access_log(request, paper_id):
    gate.authorize(request.user, paper_id, Can.SEE_LOG, "view_log", request.ip)
    view = gate.view_paper(request.user, paper_id, request.ip, discussion=False)
    return _paper_page(request, view, "papers/access_log.html")


@require_http_methods(["GET", "POST"])
def invite(request, paper_id):
    if request.method == "POST":
        return _send_invitations(request, paper_id)
    gate.authorize(request.user, paper_id, Can.MANAGE, "invite", request.ip)
    view = gate.view_paper(request.user, paper_id, request.ip, discussion=False)
    if not view.can_manage:
        return redirect("forum", paper_id)
    context = {"view": view, "suggestions": matching.suggest(paper_id)}
    return render(request, "papers/invite.html", context)


def _send_invitations(request, paper_id):
    """One bad address does not stop the others."""
    failed = False
    for email in request.POST.getlist("email") or [""]:
        try:
            actions.invite(request.user, paper_id, email, request.POST.get("role", ""))
        except ValidationError as error:
            failed = True
            messages.error(request, " ".join([f"{email}:", *error.messages] if email else error.messages))
        else:
            messages.success(request, f"Invited {email}.")
    return redirect("paper_invite" if failed else "paper_people", paper_id)


@require_POST
def coauthors(request, paper_id):
    actions.set_coauthors(request.user, paper_id, request.POST.getlist("coauthors"))
    return redirect("forum", paper_id)


@require_http_methods(["GET", "POST"])
def deadline(request, paper_id):
    if request.method == "POST":
        dates = actions.change_deadline(request.user, paper_id, _date(request.POST.get("deadline")))
        messages.success(request, f"The deadline of this paper is {dates.deadline:%d %b %Y}.")
        return redirect("forum", paper_id)
    gate.authorize(request.user, paper_id, Can.MANAGE, "change_deadline", request.ip)
    view = gate.view_paper(request.user, paper_id, request.ip, discussion=False)
    if not view.can_manage:
        return redirect("forum", paper_id)
    asked = request.GET if "deadline" in request.GET else None
    form = DeadlineForm(asked, initial={"deadline": view.new_venue_deadline or view.dates.deadline})
    dates = None
    if form.is_valid():
        try:
            dates = actions.preview_deadline(request.user, paper_id, form.cleaned_data["deadline"])
        except ValidationError as error:
            form.add_error(None, error)
    return render(request, "papers/deadline.html", {"view": view, "form": form, "dates": dates})


@require_POST
def draft_upload(request, paper_id):
    """`shown` lists every reader the form displayed, `allow` the ones left ticked."""
    shown, allowed = ({integer(v) for v in request.POST.getlist(name)} for name in ("shown", "allow"))
    form = UploadForm(files=request.FILES)
    if not form.is_valid():
        raise ValidationError(form.errors.as_data())
    actions.upload_draft(request.user, paper_id, form.cleaned_data["pdf"], exclude=shown - allowed)
    messages.success(request, "The new draft is uploaded.")
    return redirect("forum", paper_id)


@require_POST
def close(request, paper_id):
    actions.close_paper(request.user, paper_id)
    return redirect("forum", paper_id)


ANSWERED = {
    "accepted": "You accepted the invitation.",
    "declined": "You declined the invitation.",
    "withdrawn": "You withdrew from the paper and can no longer open it.",
}


@require_POST
def respond(request, participant_id):
    state = actions.respond(request.user, participant_id, accept=request.POST.get("accept") == "yes")
    messages.success(request, ANSWERED[state])
    return redirect("tasks")


@require_POST
def remove(request, participant_id):
    actions.remove(request.user, participant_id)
    return back(request)


@require_POST
def review(request, participant_id):
    signed = {"yes": True, "no": False}.get(request.POST.get("signed"))
    submit = request.POST.get("action") == "submit"
    if request.accepts("text/html"):
        actions.save_review(request.user, participant_id, request.POST, submit, signed)
        return back(request)
    try:
        actions.save_review(request.user, participant_id, request.POST, submit, signed)
    except ValidationError as error:
        fields = error.message_dict if hasattr(error, "error_dict") else {}
        return JsonResponse({"errors": error.messages, "fields": fields}, status=400)
    return JsonResponse({})


@require_POST
def reveal(request, participant_id):
    actions.reveal_identity(request.user, participant_id)
    return back(request)


@require_GET
def draft(request, draft_id):
    """The PDF viewer. Reviewers write beside it; authors read submitted comments."""
    view, line = gate.view_draft(request.user, draft_id, request.ip)
    mine = _mine(view)
    writing = view.role is Role.REVIEWER and not (mine and mine.submitted_at)
    comments = [
        {"by": review.by, "highlight": highlight}
        for review in view.reviews
        for highlight in review.highlights
    ]
    here = [c for c in comments if c["highlight"].draft_id == draft_id]
    here.sort(key=lambda c: (c["highlight"].page, c["highlight"].id))
    context = {
        "view": view,
        "draft": line,
        "mine": mine,
        "writing": writing,
        "late": writing and is_late(view.my_review_due),
        "comments": here,
        "comments_elsewhere": len(comments) - len(here),
        "boxes": [{"id": h.id, "page": h.page, "rects": h.rects} for h in (c["highlight"] for c in here)],
        "form": forms_engine.build(view.review_fields, initial=mine.raw_answers if mine else None),
    }
    return render(request, "papers/draft.html", context)


@require_GET
def draft_file(request, draft_id):
    response = FileResponse(
        gate.open_pdf(request.user, draft_id, request.ip),
        content_type="application/pdf",
        filename=f"draft-{draft_id}.pdf",
    )
    response["Cache-Control"] = "no-store"
    response["Accept-Ranges"] = "none"
    return response


@require_POST
def draft_access(request, draft_id):
    person_id, allowed = integer(request.POST.get("person")), request.POST.get("allowed") == "yes"
    actions.set_access(request.user, draft_id, person_id, allowed)
    return back(request)


@require_POST
def highlight_add(request, draft_id):
    """JSON in and out: {"page", "rects", "quote", "body"} to {"id"}."""
    try:
        highlight = actions.HighlightInput(**json.loads(request.body))
    except (ValueError, TypeError, RecursionError) as error:
        raise ValidationError("Malformed highlight.") from error
    return JsonResponse({"id": actions.add_highlight(request.user, draft_id, highlight)}, status=201)


@require_POST
def highlight_delete(request, highlight_id):
    actions.delete_highlight(request.user, highlight_id)
    return JsonResponse({})


@require_POST
def reply(request, review_id):
    parent = request.POST.get("parent")
    parent_id = integer(parent) if parent else None
    actions.add_reply(request.user, review_id, parent_id, request.POST.get("body", ""))
    return back(request)


# Profiles and labs


@require_GET
def profile(request):
    papers = [paper for paper in gate.visible_papers(request.user) if paper.role in AUTHORS]
    balance = matching.balance(request.user.id)
    context = {
        "person": request.user,
        "is_self": True,
        "papers": papers,
        "balance": balance,
        "owed": -balance,
    }
    return render(request, "papers/profile.html", context)


@require_http_methods(["GET", "POST"])
def profile_edit(request):
    """`next` is the page to return to after saving."""
    person = request.user
    links = ("homepage", "scholar", "orcid", "linkedin")
    initial = {name: getattr(person, name) for name in ("name", "lab", *links)}
    initial["topics"] = [topic.name for topic in person.topics.all()]
    form = ProfileForm(request.POST or None, initial=initial)
    if form.is_valid():
        data = form.cleaned_data
        profile = actions.ProfileInput(
            name=data["name"],
            lab_id=data["lab"] and data["lab"].id,
            topics=data["topics"],
            **{name: data[name] for name in links},
        )
        try:
            actions.update_profile(person, profile)
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Your profile is saved.")
            return go(request, request.GET.get("next", ""), "profile")
    return render(request, "papers/profile_edit.html", {"form": form})


@require_GET
def person(request, person_id):
    if person_id == request.user.id:
        return redirect("profile")
    someone = get_object_or_404(Person.objects.listed(), pk=person_id)
    return render(request, "papers/profile.html", {"person": someone})


@require_GET
def lab(request):
    labs = request.user.led_labs.order_by("name").prefetch_related("members")
    if not labs:
        raise Http404
    papers = gate.lab_papers(request.user)
    papers.sort(key=lambda paper: (paper.closed_at is not None, paper.dates.deadline))
    context = {"labs": labs, "papers": papers, "max_quota": actions.MAX_GIVE_QUOTA}
    return render(request, "papers/lab.html", context)


@require_POST
def lab_schedule(request, lab_id):
    days = [integer(request.POST.get(name)) for name in ("request", "draft", "review")]
    try:
        base = schedule.Base(*days)
    except ValueError as error:
        raise ValidationError(str(error)) from error
    actions.set_lab_base(request.user, lab_id, base)
    messages.success(request, "The schedule for new papers is saved.")
    return redirect("lab")


@require_POST
def lab_quota(request, person_id):
    actions.set_give_quota(request.user, person_id, integer(request.POST.get("n")))
    messages.success(request, "The number of reviews to give is saved.")
    return redirect("lab")
