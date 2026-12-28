"""Facts only. Status, lateness, load and obligations are derived, so never add a column for them."""

from collections.abc import Iterable

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, OuterRef, Prefetch, Q, QuerySet, Subquery, prefetch_related_objects
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.functional import cached_property

from core import forms_engine, schedule


def _base_is_ordered(name: str) -> models.CheckConstraint:
    return models.CheckConstraint(
        name=name,
        condition=Q(base_review__gte=1, base_draft__gte=F("base_review"), base_request__gte=F("base_draft")),
    )


class HasBase(models.Model):
    base_request = models.PositiveSmallIntegerField(default=21)
    base_draft = models.PositiveSmallIntegerField(default=14)
    base_review = models.PositiveSmallIntegerField(default=7)

    class Meta:
        abstract = True

    @property
    def base(self) -> schedule.Base:
        return schedule.Base(self.base_request, self.base_draft, self.base_review)


class Lab(HasBase):
    name = models.CharField(max_length=200, unique=True)
    lead = models.ForeignKey("Person", models.PROTECT, null=True, blank=True, related_name="led_labs")

    class Meta:
        constraints = [_base_is_ordered("lab_base_ordered")]

    def __str__(self):
        return self.name

    def clean(self):
        try:
            schedule.Base(self.base_request, self.base_draft, self.base_review)
        except ValueError as error:
            # On a field, because Django then leaves out the raw text of the constraint above.
            raise ValidationError({"base_request": str(error)}) from error


class Topic(models.Model):
    name = models.CharField(max_length=80)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(Lower("name"), name="topic_name_unique")]

    def __str__(self):
        return self.name


class PersonManager(BaseUserManager):
    def get_by_natural_key(self, email):
        return self.get(email=email.strip().lower())

    def create_superuser(self, email, password):
        person = self.model(email=email.strip().lower(), is_admin=True)
        person.set_password(password)
        person.save()
        return person

    def listed(self) -> QuerySet:
        """Whom any member may find. Coauthors from outside are known only on their own papers."""
        ours = Q(pk__in=[])
        for domain in settings.ALLOWED_EMAIL_DOMAINS:
            ours |= Q(email__endswith=f"@{domain}")
        return self.filter(ours, is_active=True)


class Person(AbstractBaseUser):
    """Anyone who can be named on a paper. People without an account have an unusable password."""

    email = models.EmailField(unique=True)
    name = models.CharField(max_length=200, blank=True)
    lab = models.ForeignKey(Lab, models.PROTECT, null=True, blank=True, related_name="members")
    give_per_paper = models.PositiveSmallIntegerField(default=2)
    topics = models.ManyToManyField(Topic, blank=True)
    homepage = models.URLField(blank=True)
    scholar = models.URLField("Google Scholar", blank=True)
    orcid = models.URLField("ORCID", blank=True)
    linkedin = models.URLField("LinkedIn", blank=True)
    is_active = models.BooleanField(default=True)
    is_admin = models.BooleanField(default=False)
    joined_at = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = "email"
    objects = PersonManager()

    class Meta:
        verbose_name_plural = "people"
        constraints = [
            models.CheckConstraint(name="person_email_lowercase", condition=Q(email=Lower("email")))
        ]

    def __str__(self):
        return self.name or self.email

    def clean(self):
        super().clean()
        self.email = self.email.lower()

    @property
    def is_staff(self):
        return self.is_admin

    def has_perm(self, perm, obj=None):
        return self.is_active and self.is_admin

    def has_module_perms(self, app_label):
        return self.is_active and self.is_admin


class VenueForm(models.Model):
    """Immutable. An edit is a new row, so old papers and reviews keep the form they were written with."""

    class Kind(models.TextChoices):
        SUBMISSION = "submission"
        REVIEW = "review"

    kind = models.CharField(max_length=10, choices=Kind)
    series = models.CharField(max_length=200, blank=True, help_text="Blank for the generic form.")
    fields = models.JSONField(validators=[forms_engine.check])
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.series or 'Generic'} {self.kind} form, {self.created_at:%d %b %Y}"

    @property
    def schema(self) -> tuple[forms_engine.Field, ...]:
        return forms_engine.load(self.fields)


class Venue(models.Model):
    class Source(models.TextChoices):
        CCFDDL = "ccfddl"
        OPENREVIEW = "openreview"
        MANUAL = "manual"

    source = models.CharField(max_length=10, choices=Source)
    external_id = models.CharField(max_length=200)
    round_no = models.PositiveSmallIntegerField(default=1)
    series = models.CharField(max_length=200, db_index=True)
    year = models.PositiveSmallIntegerField()
    full_name = models.CharField(max_length=500)
    short_name = models.CharField(max_length=200)
    area = models.CharField(max_length=100, blank=True)
    website = models.URLField(max_length=500, blank=True)
    contact = models.EmailField(blank=True)
    location = models.CharField(max_length=300, blank=True)
    dates = models.CharField(max_length=200, blank=True)
    tz = models.CharField(max_length=10)
    cutoff_utc = models.DateTimeField()
    deadline = models.DateField(db_index=True)
    abstract_cutoff_utc = models.DateTimeField(null=True, blank=True)
    submission_form = models.ForeignKey(VenueForm, models.PROTECT, null=True, blank=True, related_name="+")
    revision = models.PositiveIntegerField(default=1, help_text="Goes up each time the deadline changes.")
    hidden = models.BooleanField(default=False)
    locked = models.BooleanField(default=False, help_text="The daily sync leaves locked venues alone.")
    synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["deadline", "short_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id", "round_no"], name="venue_source_identity"
            )
        ]

    def __str__(self):
        return self.short_name

    @property
    def printed_deadline(self):
        """The deadline as the call for papers prints it, in the venue's own time zone."""
        return self.cutoff_utc.astimezone(schedule.zone(self.tz)).replace(tzinfo=None)


class Paper(HasBase):
    owner = models.ForeignKey(Person, models.PROTECT, related_name="owned_papers")
    lab = models.ForeignKey(Lab, models.PROTECT)
    title = models.CharField(max_length=500)
    abstract = models.TextField()
    topics = models.ManyToManyField(Topic, blank=True)
    review_form = models.ForeignKey(VenueForm, models.PROTECT, related_name="+")
    submission_form = models.ForeignKey(VenueForm, models.PROTECT, null=True, related_name="+")
    extra = models.JSONField(default=dict)
    venue = models.ForeignKey(Venue, models.PROTECT, null=True, related_name="papers")
    venue_revision_seen = models.PositiveIntegerField(null=True)
    deadline = models.DateField()
    draft_due = models.DateField()
    reviews_due = models.DateField()
    give_back = models.PositiveSmallIntegerField()
    schedule_rev = models.PositiveIntegerField(default=1)
    pulled_in_on = models.DateField(null=True)
    dates_changed_at = models.DateTimeField(null=True)
    registered_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            _base_is_ordered("paper_base_ordered"),
            models.CheckConstraint(
                name="paper_dates_ordered",
                condition=Q(draft_due__lte=F("reviews_due"), reviews_due__lte=F("deadline")),
            ),
            models.CheckConstraint(
                name="paper_venue_revision_seen",
                condition=Q(venue=None, venue_revision_seen=None)
                | Q(venue__isnull=False, venue_revision_seen__isnull=False),
            ),
        ]

    def __str__(self):
        return self.title

    @property
    def dates(self) -> schedule.Dates:
        return schedule.Dates(self.draft_due, self.reviews_due, self.deadline)

    @property
    def new_venue_deadline(self):
        """The venue's deadline, if it moved away from this paper's and the owner has not confirmed that."""
        if self.venue is None or self.venue.revision == self.venue_revision_seen:
            return None
        return self.venue.deadline if self.venue.deadline != self.deadline else None

    @property
    def review_counts(self) -> tuple[int, int]:
        """Submitted reviews, and reviewers still taking part.

        Tell authors nothing finer about anonymous reviews: comparing these two sets person by person,
        instead of the two numbers, shows whose review it is as soon as one reviewer leaves.
        """
        people = self.participants.all()
        active = [p for p in people if p.role == Participant.Role.REVIEWER and p.state == "accepted"]
        return sum(p.submitted_at is not None for p in people), len(active)


class Participant(models.Model):
    class Role(models.TextChoices):
        AUTHOR = "author"
        REVIEWER = "reviewer"
        VIEWER = "viewer"

    ACTIVE = Q(accepted=True, ended_at=None)
    PENDING = Q(accepted=None, ended_at=None)

    paper = models.ForeignKey(Paper, models.PROTECT, related_name="participants")
    person = models.ForeignKey(Person, models.PROTECT, related_name="participations")
    role = models.CharField(max_length=10, choices=Role)
    invited_at = models.DateTimeField(default=timezone.now)
    responded_at = models.DateTimeField(null=True)
    accepted = models.BooleanField(null=True)
    ended_at = models.DateTimeField(null=True)
    alias = models.CharField(max_length=4)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["paper", "person"], name="participant_once_per_paper"),
            models.UniqueConstraint(fields=["paper", "alias"], name="participant_alias_unique"),
            models.CheckConstraint(
                name="participant_answer_is_dated",
                condition=Q(accepted=None, responded_at=None)
                | Q(accepted__isnull=False, responded_at__isnull=False),
            ),
        ]

    @property
    def state(self) -> str:
        if self.ended_at:
            return "withdrawn" if self.accepted is False else "removed"
        return {None: "invited", True: "accepted", False: "declined"}[self.accepted]

    @property
    def submitted_at(self):
        review = getattr(self, "review", None)
        return review and review.submitted_at

    @cached_property
    def first_grant_at(self):
        """`load_people` fills this in for many people at once."""
        return _grant_times(self.person_id, self.paper_id).first()

    @property
    def access_from(self):
        """The day this person could first open a draft, or None if they cannot open one now."""
        if self.state != "accepted" or self.first_grant_at is None:
            return None
        return timezone.localdate(max(self.first_grant_at, self.responded_at))

    @property
    def review_due(self):
        return schedule.review_due(self.paper.dates, self.access_from, self.paper.pulled_in_on)


class Draft(models.Model):
    paper = models.ForeignKey(Paper, models.PROTECT, related_name="drafts")
    number = models.PositiveIntegerField()
    path = models.CharField(max_length=100, unique=True)
    sha256 = models.CharField(max_length=64)
    size = models.PositiveIntegerField()
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["number"]
        constraints = [models.UniqueConstraint(fields=["paper", "number"], name="draft_number_unique")]


class Grant(models.Model):
    draft = models.ForeignKey(Draft, models.PROTECT, related_name="grants")
    person = models.ForeignKey(Person, models.PROTECT, related_name="grants")
    granted_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["draft", "person"], name="grant_once_per_draft")]


def _grant_times(person, paper) -> QuerySet:
    grants = Grant.objects.filter(person=person, draft__paper=paper, revoked_at=None)
    return grants.order_by("granted_at").values_list("granted_at", flat=True)


def load_people(papers: Iterable[Paper]) -> list[Paper]:
    """Load everybody on these papers with their reviews and access, in one query for any number."""
    papers = list(papers)
    first_grant = Subquery(_grant_times(OuterRef("person"), OuterRef("paper"))[:1])
    people = Participant.objects.select_related("person", "review").annotate(first_grant_at=first_grant)
    prefetch_related_objects(papers, Prefetch("participants", people))
    return papers


class Review(models.Model):
    participant = models.OneToOneField(Participant, models.PROTECT)
    draft = models.ForeignKey(Draft, models.PROTECT)
    answers = models.JSONField(default=dict)
    signed = models.BooleanField(null=True)
    updated_at = models.DateTimeField(default=timezone.now)
    submitted_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                name="review_submitted_means_signature_chosen",
                condition=Q(submitted_at=None, signed=None)
                | Q(submitted_at__isnull=False, signed__isnull=False),
            )
        ]


class Highlight(models.Model):
    participant = models.ForeignKey(Participant, models.PROTECT, related_name="highlights")
    draft = models.ForeignKey(Draft, models.PROTECT)
    page = models.PositiveIntegerField()
    rects = models.JSONField(default=list, help_text="[x0, y0, x1, y1] boxes in PDF page units.")
    quote = models.TextField(blank=True)
    body = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["draft_id", "page", "id"]


class Reply(models.Model):
    review = models.ForeignKey(Review, models.PROTECT, related_name="replies")
    parent = models.ForeignKey("self", models.PROTECT, null=True)
    author = models.ForeignKey(Person, models.PROTECT)
    body = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name_plural = "replies"
        ordering = ["created_at", "id"]


class AccessLog(models.Model):
    """Append-only: the app's database role has no UPDATE or DELETE here. Only core.gate writes it."""

    at = models.DateTimeField(default=timezone.now)
    actor = models.ForeignKey(Person, models.PROTECT)
    paper = models.ForeignKey(Paper, models.PROTECT)
    draft = models.ForeignKey(Draft, models.PROTECT, null=True)
    action = models.CharField(max_length=20)
    allowed = models.BooleanField()
    ip = models.GenericIPAddressField(null=True)

    class Meta:
        verbose_name_plural = "access log"
        ordering = ["-at", "-id"]
        indexes = [models.Index(fields=["paper", "-at"])]


class EmailLog(models.Model):
    """What was sent, never what should be sent. Only the mail package writes it."""

    dedup_key = models.CharField(max_length=300, unique=True)
    to = models.ForeignKey(Person, models.PROTECT, related_name="emails")
    kind = models.CharField(max_length=30)
    paper = models.ForeignKey(Paper, models.PROTECT, null=True)
    subject = models.CharField(max_length=700)
    body = models.TextField()
    attempts = models.PositiveSmallIntegerField(default=0)
    next_try_at = models.DateTimeField(null=True)
    sent_at = models.DateTimeField(null=True)
    failed_at = models.DateTimeField(null=True)
    read_at = models.DateTimeField(null=True)
    last_error = models.TextField(blank=True)

    class Meta:
        verbose_name_plural = "email log"
        indexes = [models.Index(fields=["to", "-sent_at"])]


class TickRun(models.Model):
    finished_at = models.DateTimeField(default=timezone.now, db_index=True)
