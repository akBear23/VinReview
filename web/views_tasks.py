"""Tasks, notifications, activity, search and health."""

from collections.abc import Container, Iterable
from datetime import timedelta

from django.contrib.auth.decorators import login_not_required
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.timesince import timesince
from django.views.decorators.http import require_GET, require_POST

from core import feeds, gate
from core.gate import PaperHeader
from core.models import Person, TickRun
from core.obligations import Kind, is_late, obligations
from mail.outbox import inbox, mark_read
from web.forms import integer
from web.navigation import back

TICK_SILENCE_LIMIT = timedelta(minutes=10)
PAGE_SIZE = 50
LABELS = {
    Kind.ANSWER: "Answer the invitation",
    Kind.FIND_REVIEWERS: "Invite at least two reviewers",
    Kind.UPLOAD: "Upload the draft",
    Kind.REVIEW: "Review the draft",
    Kind.SUBMIT: "Submit to the venue yourself, then close the paper",
}


def _page(request, rows: list):
    return Paginator(rows, PAGE_SIZE).get_page(request.GET.get("page"))


def task_list(actor: Person, papers: Iterable[PaperHeader], kinds: Container[Kind] = Kind) -> list[dict]:
    """The actor's obligations on these papers, unfinished ones first, by due date."""
    by_id = {paper.id: paper for paper in papers}
    drafts = gate.latest_drafts(actor, by_id.values())
    owed = [
        duty
        for duty in obligations(timezone.localdate(), actor.id)
        if duty.paper_id in by_id and duty.kind in kinds
    ]
    return [
        {
            "paper": by_id[duty.paper_id],
            "label": LABELS[duty.kind],
            "url": _task_url(duty.kind, by_id[duty.paper_id], drafts.get(duty.paper_id)),
            "due": duty.due,
            "done_at": duty.done_at,
            "late": is_late(duty.due, duty.done_at),
        }
        for duty in sorted(owed, key=lambda duty: (duty.done_at is not None, duty.due))
    ]


def _task_url(kind: Kind, paper: PaperHeader, draft_id: int | None) -> str:
    """The place where the task is done, or the paper's page when that place is gone."""
    if kind is Kind.REVIEW and draft_id:
        return reverse("draft", args=[draft_id])
    if paper.closed_at is None:
        if kind is Kind.FIND_REVIEWERS:
            return reverse("paper_invite", args=[paper.id])
        if kind is Kind.UPLOAD:
            return reverse("paper_people", args=[paper.id]) + "#upload"
        if kind is Kind.SUBMIT:
            return reverse("forum", args=[paper.id]) + "#close"
    return reverse("forum", args=[paper.id])


@require_GET
def tasks(request):
    """Grouped by venue. Groups with the nearest unfinished task come first, finished ones last."""
    groups: dict[int | None, dict] = {}
    for task in task_list(request.user, gate.visible_papers(request.user)):
        paper = task["paper"]
        group = groups.setdefault(
            paper.venue_id, {"name": paper.venue_name, "tasks": [], "pending": 0, "completed": 0}
        )
        group["completed" if task["done_at"] else "pending"] += 1
        group["tasks"].append(task)
    return render(request, "tasks/tasks.html", {"groups": groups.values()})


@require_GET
def notifications(request):
    emails = inbox(request.user)
    unread = sum(email.read_at is None for email in emails)
    return render(request, "tasks/notifications.html", {"page": _page(request, emails), "unread": unread})


@require_POST
def notifications_read(request):
    """The messages in `id`, or all of them when there is none."""
    ids = [integer(value) for value in request.POST.getlist("id")]
    mark_read(request.user, ids or [email.id for email in inbox(request.user)])
    return back(request) if ids else redirect("notifications")


@require_GET
def activity(request):
    page = _page(request, feeds.activity(request.user))
    just_now = timezone.now() - timedelta(minutes=1)
    rows = [
        (event, "just now" if event.at > just_now else f"{timesince(event.at, depth=1)} ago")
        for event in page
    ]
    return render(request, "tasks/activity.html", {"page": page, "rows": rows})


@require_GET
def search(request):
    q = request.GET.get("q", "").strip()
    context = {"q": q, "results": feeds.search(request.user, q), "min_query": feeds.MIN_QUERY}
    return render(request, "tasks/search.html", context)


@login_not_required
@require_GET
def health(request):
    """503 when the database is unreachable (raises) or no tick has finished lately."""
    last = TickRun.objects.order_by("-finished_at").values_list("finished_at", flat=True).first()
    ok = last is not None and timezone.now() - last < TICK_SILENCE_LIMIT
    return JsonResponse({"ok": ok, "last_tick": last}, status=200 if ok else 503)
