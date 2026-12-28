"""Loaded into every template, so no {% load %} is needed."""

from django import template
from django.templatetags.static import static
from django.utils import timezone
from django.utils.dateformat import format as format_date
from django.utils.html import format_html

from core.markup import render_markdown

register = template.Library()
register.filter("markdown", render_markdown)


@register.filter(expects_localtime=True)
def day(value):
    """28 Dec 2026"""
    return format_date(value, "d M Y") if value else ""


@register.filter
def when(value):
    """28 Dec 2026, 18:59 Indochina Time"""
    return format_date(timezone.localtime(value), "d M Y, H:i") + " Indochina Time" if value else ""


@register.simple_tag
def icon(name):
    """A decorative icon from static/img/icons.svg. Put a text label next to it."""
    return format_html(
        '<svg class="icon" aria-hidden="true"><use href="{}#{}"></use></svg>', static("img/icons.svg"), name
    )
