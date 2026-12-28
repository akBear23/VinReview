from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, SetPasswordForm
from django.core.exceptions import ValidationError
from django.forms.renderers import TemplatesSetting

from core import actions
from core.models import Lab, Person, Topic

integer = forms.IntegerField(max_value=2**31).clean


class Renderer(TemplatesSetting):
    """Makes `{{ form }}` and `{{ field.as_field_group }}` use this site's field layout."""

    form_template_name = "forms/form.html"
    field_template_name = "forms/field.html"


class KeywordsField(forms.CharField):
    """Comma-separated topics, with known ones suggested."""

    def __init__(self, **options):
        super().__init__(help_text="Separate with commas. Pick known topics where you can.", **options)
        self.widget.attrs["autocomplete"] = "off"
        self.suggestions = Topic.objects.all  # Not called: a queryset kept here would never see new topics.

    def to_python(self, value):
        return [name.strip() for name in super().to_python(value).split(",") if name.strip()]

    def prepare_value(self, value):
        return value if isinstance(value, str) or value is None else ", ".join(value)


class PdfField(forms.FileField):
    """The site's field template shows its own "Choose PDF" button: browsers do not let a page name theirs."""

    is_pdf = True
    widget = forms.FileInput(attrs={"accept": "application/pdf,.pdf", "class": "visually-hidden"})


class DeadlineForm(forms.Form):
    deadline = forms.DateField(
        help_text="The day it closes in Viet Nam time. If your venue uses AoE, enter the day it prints.",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )


class LoginForm(AuthenticationForm):
    def clean_username(self):
        return self.cleaned_data["username"].lower()

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not actions.email_domain_allowed(user.email):
            raise self.get_invalid_login_error()


class PasswordLinkForm(PasswordResetForm):
    """Unlike Django's form, this also reaches invited people who have never had a password."""

    def get_users(self, email):
        if actions.email_domain_allowed(email):
            yield from Person.objects.filter(email=email.lower(), is_active=True)


class SignUpForm(PasswordLinkForm):
    def clean_email(self):
        try:
            return actions.sign_up(self.cleaned_data["email"]).email
        except ValidationError as error:
            raise ValidationError(error.messages) from error


class ActivateForm(SetPasswordForm):
    """First password: also collect what matching and scheduling need."""

    name = forms.CharField(label="Full name", max_length=200)
    lab = forms.ModelChoiceField(
        Lab.objects.order_by("name"),
        required=False,
        help_text="Its lead sets your review schedule. You can choose it later in your profile.",
    )
    topics = KeywordsField(label="Research topics")
    field_order = ["name", "lab", "topics", "new_password1", "new_password2"]

    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        self.initial.setdefault("name", user.name)

    def save(self, commit=True):
        lab = self.cleaned_data["lab"]
        profile = actions.ProfileInput(self.cleaned_data["name"], lab and lab.pk, self.cleaned_data["topics"])
        actions.update_profile(self.user, profile)
        return super().save(commit)
