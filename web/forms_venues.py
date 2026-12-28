from email.utils import parseaddr

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from core.forms_engine import MAX_LENGTH, MarkdownField
from core.models import Paper
from web.forms import KeywordsField, PdfField

MAX_COAUTHORS = 100


class CoauthorsField(forms.Field):
    """The addresses posted by forms/people_picker.html."""

    widget = forms.MultipleHiddenInput

    def clean(self, value):
        addresses = [address.strip() for address in value or [] if address.strip()]
        if len(addresses) > MAX_COAUTHORS:
            raise ValidationError(f"List at most {MAX_COAUTHORS} coauthors.")
        for address in addresses:
            try:
                validate_email(parseaddr(address)[1])
            except ValidationError:
                raise ValidationError(f"{address} is not an email address.") from None
        return addresses


class SubmissionForm(forms.Form):
    """What every paper needs. A venue's own questions are a second form from core.forms_engine."""

    title = forms.CharField(max_length=Paper._meta.get_field("title").max_length)
    coauthors = CoauthorsField(required=False)
    keywords = KeywordsField(label="Keywords")
    abstract = MarkdownField(max_length=MAX_LENGTH)
    pdf = PdfField(
        label="PDF", required=False, help_text="You can also upload it later, before the draft date below."
    )
