from django.conf import settings
from django.contrib import messages
from django.core.exceptions import BadRequest, ValidationError
from django.http import JsonResponse

from web.navigation import back

# KaTeX writes style attributes, PDF.js decodes images with WebAssembly in a worker.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self' 'wasm-unsafe-eval'",
        "style-src 'self'",
        "style-src-attr 'unsafe-inline'",
        "font-src 'self' data:",
        "img-src 'self' data: blob:",
        "connect-src 'self'",
        "worker-src 'self'",
        "form-action 'self'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    ]
)


class BrowserPolicy:
    """Sets `request.ip` and the Content-Security-Policy header."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        source = "HTTP_X_REAL_IP" if settings.BEHIND_PROXY else "REMOTE_ADDR"
        request.ip = request.META.get(source) or None
        response = self.get_response(request)
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        return response


class RejectionsAsMessages:
    """A ValidationError a POST view does not catch becomes a message on the page the form was on.

    Views with long forms should catch it and show the form again, so nothing typed is lost. NUL, which
    PostgreSQL cannot store or compare, is refused here for every form and address.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        lists = [kwargs.values(), *(v for data in (request.GET, request.POST) for _, v in data.lists())]
        if not any("\0" in str(value) for values in lists for value in values):
            return None
        if request.method != "POST":
            raise BadRequest("NUL in the address")
        return self.process_exception(request, ValidationError("Remove the invisible NUL character."))

    def process_exception(self, request, exception):
        if not isinstance(exception, ValidationError) or request.method != "POST":
            return None
        if not request.accepts("text/html"):
            return JsonResponse({"errors": exception.messages}, status=400)
        messages.error(request, " ".join(exception.messages))
        return back(request)
