"""Django admin for administrators. Drafts, reviews, highlights and replies are deliberately absent."""

import json

from django import forms
from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.utils.html import format_html

from core import actions, schedule
from core.models import AccessLog, EmailLog, Lab, Person, Topic, Venue, VenueForm

admin.site.site_header = admin.site.site_title = "VinReview administration"
admin.site.login = login_required(admin.site.login)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Lab)
class LabAdmin(admin.ModelAdmin):
    list_display = ["name", "lead", "base_request", "base_draft", "base_review"]
    autocomplete_fields = ["lead"]


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    search_fields = ["name"]


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    list_display = ["email", "name", "lab", "is_active", "is_admin"]
    list_filter = ["lab", "is_active", "is_admin"]
    search_fields = ["email", "name"]
    fields = ["email", "name", "lab", "give_per_paper", "topics", "is_active", "is_admin"]
    autocomplete_fields = ["topics"]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.set_unusable_password()
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        return False


EXAMPLE_FIELDS = [
    {"name": "tldr", "label": "TL;DR", "kind": "text", "max_length": 250, "help": "One sentence."},
    {
        "name": "track",
        "label": "Track",
        "kind": "choice",
        "required": True,
        "options": [{"value": "main", "label": "Main track"}, {"value": "demo", "label": "Demo track"}],
    },
]


class VenueFormAdminForm(forms.ModelForm):
    class Meta:
        model = VenueForm
        fields = ["kind", "series", "fields"]
        help_texts = {
            "fields": format_html(
                "A JSON list with one entry per question. The kinds are {}. "
                "The last three need options, and the values of a score are whole numbers. Example:"
                "<pre>{}</pre>",
                "text, markdown, choice, choices and score",
                json.dumps(EXAMPLE_FIELDS, indent=2),
            )
        }


@admin.register(VenueForm)
class VenueFormAdmin(admin.ModelAdmin):
    """Forms are immutable: add a new version instead of editing one."""

    form = VenueFormAdminForm
    list_display = ["series", "kind", "created_at"]
    list_filter = ["kind"]
    search_fields = ["series"]

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class VenueAdminForm(forms.ModelForm):
    printed_deadline = forms.DateTimeField(
        help_text="As the call for papers prints it, in the time zone below."
    )
    printed_abstract_deadline = forms.DateTimeField(required=False)
    tz = forms.CharField(label="Time zone", help_text="AoE, PT, UTC, UTC+8…", initial="AoE")
    locked = forms.BooleanField(
        required=False, initial=True, help_text="Keep the daily sync from changing it."
    )

    class Meta:
        model = Venue
        fields = [
            "series", "year", "short_name", "full_name", "printed_deadline", "printed_abstract_deadline",
            "tz", "area", "website", "contact", "location", "dates", "submission_form", "hidden", "locked",
        ]  # fmt: skip

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["submission_form"].queryset = VenueForm.objects.filter(kind=VenueForm.Kind.SUBMISSION)
        if self.instance.pk:
            self.initial["printed_deadline"] = self.instance.printed_deadline
            abstract = self.instance.abstract_cutoff_utc
            self.initial["printed_abstract_deadline"] = abstract and abstract.astimezone(
                schedule.zone(self.instance.tz)
            ).replace(tzinfo=None)

    def clean_tz(self):
        try:
            schedule.zone(self.cleaned_data["tz"])
        except ValueError as error:
            raise ValidationError(str(error)) from error
        return self.cleaned_data["tz"]

    def clean(self):
        values = super().clean()
        for name in ("printed_deadline", "printed_abstract_deadline"):
            if values.get(name):
                values[name] = values[name].replace(tzinfo=None)
        return values


@admin.register(Venue)
class VenueAdmin(admin.ModelAdmin):
    form = VenueAdminForm
    list_display = ["short_name", "year", "deadline", "source", "locked", "hidden", "synced_at"]
    list_filter = ["source", "locked", "hidden", "area"]
    search_fields = ["short_name", "full_name", "series"]

    def save_model(self, request, obj, form, change):
        values = {name: value for name, value in form.cleaned_data.items() if name != "submission_form"}
        submission_form = form.cleaned_data["submission_form"]
        obj.pk = actions.save_venue(
            request.user,
            actions.VenueInput(
                venue_id=obj.pk, submission_form_id=submission_form and submission_form.pk, **values
            ),
        )

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EmailLog)
class EmailLogAdmin(ReadOnlyAdmin):
    list_display = ["kind", "to", "sent_at", "failed_at", "attempts", "last_error"]
    list_filter = ["kind", ("failed_at", admin.EmptyFieldListFilter)]
    exclude = ["body"]


@admin.register(AccessLog)
class AccessLogAdmin(ReadOnlyAdmin):
    list_display = ["at", "actor", "paper_id", "draft_id", "action", "allowed", "ip"]
    list_filter = ["action", "allowed"]
    date_hierarchy = "at"
    list_select_related = ["actor"]
