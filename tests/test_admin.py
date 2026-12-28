"""The parts of the admin site that this project adds to Django's."""

import json

import pytest
from django.urls import reverse
from django.utils.html import escape

from core import admin, forms_engine
from core.models import Lab, Person, Venue, VenueForm

VENUE = {
    "series": "NEWCONF", "year": 2030, "short_name": "NEWCONF 2030", "full_name": "New Conference",
    "printed_deadline": "2030-02-20 23:59", "tz": "AoE",
}  # fmt: skip


@pytest.fixture
def site(world, client):
    client.force_login(world.admin)
    return client


def test_a_bad_time_zone_keeps_what_was_typed(site):
    url = reverse("admin:core_venue_add")
    html = site.post(url, VENUE | {"tz": "Mars"}).content.decode()
    assert "Unknown time zone" in html and "New Conference" in html
    assert site.post(url, VENUE).status_code == 302 and Venue.objects.filter(series="NEWCONF").exists()


def test_a_venue_offers_only_submission_forms(site):
    review = VenueForm.objects.get(kind="review")
    form = VenueForm.objects.create(kind="submission", series="NEWCONF", fields=[])
    html = site.get(reverse("admin:core_venue_add")).content.decode()
    assert str(form) in html and str(review) not in html


def test_the_example_of_venue_questions_works(site):
    html = site.get(reverse("admin:core_venueform_add")).content.decode()
    assert escape(json.dumps(admin.EXAMPLE_FIELDS, indent=2)) in html
    assert len(forms_engine.load(admin.EXAMPLE_FIELDS)) == 2


def test_capital_letters_in_an_email_are_no_error(site):
    fields = {"email": "New.Person@VinUni.edu.vn", "name": "New Person", "give_per_paper": 2}
    assert site.post(reverse("admin:core_person_add"), fields).status_code == 302
    assert Person.objects.filter(email="new.person@vinuni.edu.vn").exists()


@pytest.mark.parametrize("days", [(7, 14, 21), (400, 14, 7)])
def test_an_impossible_lab_schedule_is_explained(site, days):
    fields = dict(zip(("base_request", "base_draft", "base_review"), days, strict=True))
    html = site.post(reverse("admin:core_lab_add"), fields | {"name": "New Lab"}).content.decode()
    assert "Use 1 to 365 days" in html and "lab_base_ordered" not in html
    assert not Lab.objects.filter(name="New Lab").exists()
