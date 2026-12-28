"""Home, venue pages and the submission form. These pages never show other people's papers."""

from datetime import timedelta
from itertools import groupby

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Max
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from core import actions, feeds, forms_engine, gate, schedule
from core.gate import Role
from core.models import Lab, Venue
from web.forms import DeadlineForm
from web.forms_venues import SubmissionForm
from web.navigation import console

OPEN_ON_HOME = 9
RECENT_EVENTS = 10
SYNC_IS_LATE_AFTER = timedelta(days=2)


def _open(venues):
    return venues.filter(feeds.takes_papers()).order_by("cutoff_utc", "short_name")


def _series_names(venues) -> list[str]:
    names = set(venues.order_by().values_list("series", flat=True))
    return sorted(names, key=lambda name: (name.casefold(), name))


def _consoles(papers: list[gate.PaperHeader]) -> list[dict]:
    """One link per venue and side, in the order of the newest paper."""
    links = {}
    for paper in papers:
        if found := console(paper):
            side, url = found
            links[url] = {"url": url, "label": f"{paper.venue_name} {side}s"}
    return list(links.values())


def _late_sources() -> list[dict]:
    imported = Venue.objects.exclude(source=Venue.Source.MANUAL).exclude(synced_at=None)
    sources = imported.order_by().values("source").annotate(last=Max("synced_at"))
    return [source for source in sources if source["last"] < timezone.now() - SYNC_IS_LATE_AFTER]


@require_GET
def home(request):
    papers = gate.visible_papers(request.user)
    active = [paper for paper in papers if paper.closed_at is None]
    listed = Venue.objects.filter(hidden=False)
    venues = _open(listed)
    return render(
        request,
        "venues/home.html",
        {
            "consoles": _consoles(active),
            "shared": [paper for paper in active if paper.role is Role.VIEWER],
            "has_closed": any(paper.closed_at and console(paper) for paper in papers),
            "open_venues": venues[:OPEN_ON_HOME],
            "open_count": venues.count(),
            "series_names": _series_names(listed),
            "late_sources": _late_sources() if request.user.is_admin else [],
        },
    )


@require_GET
def venue_list(request):
    q = " ".join(request.GET.get("q", "").split())[: feeds.MAX_QUERY]
    area = request.GET.get("area", "")
    listed = Venue.objects.filter(hidden=False)
    areas = listed.exclude(area="").order_by("area").values_list("area", flat=True).distinct()
    found = feeds.find_venues(q)
    if area:
        found = found.filter(area=area)
    return render(
        request,
        "venues/list.html",
        {
            "q": q,
            "area": area,
            "areas": areas,
            "open_venues": _open(found),
            "series_names": _series_names(found),
        },
    )


@require_GET
def series(request, series):
    venues = Venue.objects.filter(series=series, hidden=False).order_by("-year", "-deadline", "short_name")
    if not venues:
        raise Http404
    years = [(year, list(group)) for year, group in groupby(venues, key=lambda venue: venue.year)]
    return render(request, "venues/series.html", {"series": series, "years": years})


@require_http_methods(["GET", "POST"])
def venue(request, venue_id):
    venue = get_object_or_404(Venue.objects.select_related("submission_form"), pk=venue_id)
    mine = [paper for paper in gate.visible_papers(request.user) if paper.venue_id == venue.id]
    if venue.hidden and not mine and not request.user.is_admin:
        raise Http404
    is_open = not venue.hidden and Venue.objects.filter(feeds.takes_papers(), pk=venue.pk).exists()
    context = {"venue": venue, "is_open": is_open, "consoles": _consoles(mine)}
    if is_open:
        submission = _submission(request, venue.deadline, venue)
        if not isinstance(submission, dict):
            return submission
        context |= submission
    elif request.method == "POST":
        raise ValidationError("This venue no longer takes papers.")
    context["events"] = feeds.activity(request.user, venue.id)[:RECENT_EVENTS]
    return render(request, "venues/venue.html", context)


@require_http_methods(["GET", "POST"])
def paper_new(request):
    """For a venue that is not listed. The deadline comes first, because the schedule depends on it."""
    data = request.POST if request.method == "POST" else request.GET
    choice = DeadlineForm(data if "deadline" in data or request.method == "POST" else None)
    context = {"choice": choice}
    if choice.is_valid():
        deadline = choice.cleaned_data["deadline"]
        try:
            actions.check_deadline(deadline)
        except ValidationError as error:
            choice.add_error(None, error)
        else:
            submission = _submission(request, deadline, None)
            if not isinstance(submission, dict):
                return submission
            context |= submission | {"deadline": deadline}
    return render(request, "venues/paper_new.html", context)


def _submission(request, deadline, venue: Venue | None):
    """The form's template context, or the redirect after a paper was registered."""
    schema = venue.submission_form.schema if venue and venue.submission_form else ()
    posted = request.method == "POST"
    form = SubmissionForm(*(request.POST, request.FILES) if posted else ())
    extra = forms_engine.build(schema, request.POST if posted else None, require=False, prefix="extra")
    if posted and all([form.is_valid(), extra.is_valid()]):
        values = form.cleaned_data
        paper = actions.PaperInput(
            title=values["title"],
            abstract=values["abstract"],
            keywords=values["keywords"],
            coauthors=values["coauthors"],
            venue_id=venue and venue.id,
            deadline=None if venue else deadline,
            extra=extra.cleaned_data,
            pdf=values["pdf"],
        )
        try:
            paper_id = actions.register_paper(request.user, paper)
        except ValidationError as error:
            _show_errors(form, error)
        else:
            messages.success(request, "Your paper is registered for internal review. Next, invite reviewers.")
            return redirect("forum", paper_id)
    context = {"form": form, "extra": extra, "pdf_was_chosen": bool(request.FILES)}
    lab = request.user.lab
    if lab:
        dates = schedule.propose(lab.base, deadline, timezone.localdate())
        context |= {"dates": dates, "compressed": schedule.is_compressed(lab.base, dates)}
    else:
        context["has_labs"] = Lab.objects.exists()
    return context


def _show_errors(form: SubmissionForm, error: ValidationError) -> None:
    by_field = error.error_dict if hasattr(error, "error_dict") else {None: [error]}
    for name, errors in by_field.items():
        form.add_error(name if name in form.fields else None, errors)
