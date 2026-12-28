from django import forms
from django.conf import settings

from core.forms_engine import MAX_LENGTH, MarkdownField
from core.models import Lab
from web.forms import KeywordsField, PdfField


class ReplyForm(forms.Form):
    body = MarkdownField(label="Reply", max_length=MAX_LENGTH, widget=forms.Textarea(attrs={"rows": 4}))


class UploadForm(forms.Form):
    pdf = PdfField(
        label="PDF",
        help_text=f"Up to {settings.MAX_PDF_BYTES // 2**20} MB. Earlier versions stay available.",
        error_messages={"required": "Choose a PDF file."},
    )


class ProfileForm(forms.Form):
    name = forms.CharField(label="Full name", max_length=200)
    lab = forms.ModelChoiceField(
        Lab.objects.order_by("name"),
        required=False,
        help_text="Its lead sets your review schedule. You need a lab before you can register a paper.",
    )
    topics = KeywordsField(label="Expertise", required=False)
    homepage = forms.URLField(required=False)
    scholar = forms.URLField(label="Google Scholar", required=False)
    orcid = forms.URLField(label="ORCID", required=False)
    linkedin = forms.URLField(label="LinkedIn", required=False)
