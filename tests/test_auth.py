import re

import pytest
from django.urls import reverse

from core import actions
from core.models import Lab, Person

PASSWORD = "a long enough secret"


def link_in(mailbox) -> str:
    return re.search(r"http://testserver(/password/\S+)", mailbox[-1].body)[1]


def choose_password(client, link: str, **fields):
    form = client.get(link, follow=True)
    data = {"new_password1": PASSWORD, "new_password2": PASSWORD} | fields
    return client.post(form.redirect_chain[-1][0], data, follow=True)


def login(client, email: str, password: str = PASSWORD) -> bool:
    client.post(reverse("login"), {"username": email, "password": password})
    return "_auth_user_id" in client.session


@pytest.mark.django_db
def test_sign_up_choose_password_and_log_in(client, mailoutbox):
    lab = Lab.objects.create(name="Systems Lab")
    client.post(reverse("signup"), {"email": "New.User@vinuni.edu.vn"})
    details = {"name": "New User", "lab": lab.pk, "topics": "Graphs, Vision"}
    assert choose_password(client, link_in(mailoutbox), **details).status_code == 200
    person = Person.objects.get(email="new.user@vinuni.edu.vn")
    assert (person.name, person.lab) == ("New User", lab)
    assert {topic.name for topic in person.topics.all()} == {"Graphs", "Vision"}
    client.post(reverse("logout"))
    assert login(client, "NEW.user@vinuni.edu.vn")


def test_an_invited_person_can_set_a_password(world, client, mailoutbox):
    actions.invite(world.owner, world.paper.id, "guest@vinuni.edu.vn", "reviewer")
    client.post(reverse("password_link"), {"email": "guest@vinuni.edu.vn"})
    choose_password(client, link_in(mailoutbox), name="Guest", topics="Graphs")
    client.post(reverse("logout"))
    assert login(client, "guest@vinuni.edu.vn")


def test_reset_asks_only_for_a_password_and_the_link_works_once(world, client, mailoutbox):
    client.post(reverse("password_link"), {"email": world.owner.email})
    link = link_in(mailoutbox)
    choose_password(client, link)
    client.post(reverse("logout"))
    assert login(client, world.owner.email)
    client.post(reverse("logout"))
    assert b"No Longer Works" in client.get(link, follow=True).content


@pytest.mark.django_db
def test_other_domains_cannot_sign_up(client, mailoutbox):
    response = client.post(reverse("signup"), {"email": "someone@example.org"})
    assert response.status_code == 200 and b"vinuni.edu.vn" in response.content
    assert not mailoutbox and not Person.objects.exists()


def test_other_domains_cannot_log_in_even_as_a_coauthor(world, client, mailoutbox):
    actions.set_coauthors(world.owner, world.paper.id, ["ext@example.org"])
    client.post(reverse("password_link"), {"email": "ext@example.org"})
    assert not mailoutbox
    external = Person.objects.get(email="ext@example.org")
    external.set_password(PASSWORD)
    external.save()
    assert not login(client, "ext@example.org")


def test_deactivated_people_cannot_log_in(world, client):
    assert login(client, world.owner.email, "correct horse battery")
    client.post(reverse("logout"))
    Person.objects.filter(pk=world.owner.pk).update(is_active=False)
    assert not login(client, world.owner.email, "correct horse battery")


@pytest.mark.django_db
def test_sign_up_answers_the_same_for_known_and_unknown_addresses(client, mailoutbox):
    first = client.post(reverse("signup"), {"email": "same@vinuni.edu.vn"})
    second = client.post(reverse("signup"), {"email": "same@vinuni.edu.vn"})
    assert (first.status_code, first.url) == (second.status_code, second.url)
    assert Person.objects.count() == 1 and len(mailoutbox) == 2
