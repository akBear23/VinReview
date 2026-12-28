from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from core.gate import PaperHeader, Role

_CONSOLES = {
    Role.OWNER: "author",
    Role.COAUTHOR: "author",
    Role.REVIEWER: "reviewer",
    Role.INVITED: "reviewer",
}


def back(request):
    """Redirect to the page whose form was just posted, or home if that is not a page of this site."""
    return go(request, request.headers.get("Referer", ""), "home")


def go(request, page: str, otherwise: str):
    """Redirect to `page` if it belongs to this site."""
    ours = url_has_allowed_host_and_scheme(page, {request.get_host()}, request.is_secure())
    return redirect(page if ours else otherwise)


def console(paper: PaperHeader) -> tuple[str, str] | None:
    """The side ("Author" or "Reviewer") and address of the console that lists this paper for the viewer."""
    side = _CONSOLES.get(paper.role)
    if side is None:
        return None
    route, args = (f"{side}_console", [paper.venue_id]) if paper.venue_id else (f"other_{side}_console", [])
    return side.title(), reverse(route, args=args)
