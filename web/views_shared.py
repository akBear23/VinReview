"""Account pages, plus two small endpoints that several pages use."""

from django.contrib.auth import views as auth
from django.contrib.messages.views import SuccessMessageMixin
from django.http import HttpResponse, JsonResponse
from django.urls import reverse_lazy
from django.views.decorators.http import require_GET, require_POST

from core.feeds import MIN_QUERY, find_people
from core.forms_engine import MAX_LENGTH
from core.markup import render_markdown
from web.forms import ActivateForm, LoginForm, PasswordLinkForm, SignUpForm


class Login(auth.LoginView):
    template_name = "auth/login.html"
    form_class = LoginForm
    redirect_authenticated_user = True


class PasswordLink(auth.PasswordResetView):
    template_name = "auth/password_link.html"
    email_template_name = "auth/password_email.txt"
    subject_template_name = "auth/password_subject.txt"
    form_class = PasswordLinkForm
    success_url = reverse_lazy("password_link_sent")


class SignUp(PasswordLink):
    template_name = "auth/signup.html"
    form_class = SignUpForm


class PasswordLinkSent(auth.PasswordResetDoneView):
    template_name = "auth/password_link_sent.html"


class SetPassword(auth.PasswordResetConfirmView):
    template_name = "auth/set_password.html"
    post_reset_login = True
    success_url = reverse_lazy("home")

    def get_form_class(self):
        first_time = self.user is not None and not self.user.has_usable_password()
        return ActivateForm if first_time else auth.SetPasswordForm


class ChangePassword(SuccessMessageMixin, auth.PasswordChangeView):
    template_name = "auth/change_password.html"
    success_message = "Your password is changed."
    success_url = reverse_lazy("profile")


@require_POST
def preview(request):
    return HttpResponse(render_markdown(request.POST.get("text", "")[:MAX_LENGTH]))


@require_GET
def people_search(request):
    q = request.GET.get("q", "").strip()
    people = find_people(q)[:10] if len(q) >= MIN_QUERY else []
    return JsonResponse(
        {"people": [{"name": str(p), "email": p.email, "lab": p.lab.name if p.lab else ""} for p in people]}
    )
