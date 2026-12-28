from datetime import datetime, timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core import actions
from core.models import Lab, Person

PASSWORD = "vinreview-demo"
REVIEW = {
    "summary": "The draft compares three schedulers on two traces.",
    "strengths": "The baseline is strong, and $O(n \\log n)$ is argued well.",
    "weaknesses": "- Figure 2 has no error bars\n- The second trace is not described",
    "questions": "Does the result hold when $n > 10^6$?",
    "rating": 4,
    "confidence": 3,
}


def sample_pdf(lines: list[str]) -> bytes:
    """A small valid one-page PDF with selectable text."""
    text = "BT /F1 14 Tf 72 740 Td 22 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        " /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Times-Roman >>",
    ]
    body, offsets = "%PDF-1.4\n", []
    for number, content in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{content}\nendobj\n"
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    trailer = f"trailer << /Size {size} /Root 1 0 R >>\nstartxref\n{len(body)}\n%%EOF\n"
    return f"{body}xref\n0 {size}\n0000000000 65535 f \n{table}{trailer}".encode("latin-1")


class Command(BaseCommand):
    help = f"Fill an empty development database with made-up people, venues and papers. Password: {PASSWORD}"

    @transaction.atomic
    def handle(self, **options):
        if not settings.DEBUG:
            raise CommandError("Demo accounts have a known password. This runs only with DJANGO_DEBUG=1.")
        if Lab.objects.exists():
            raise CommandError("This database already has data.")
        domain = settings.ALLOWED_EMAIL_DOMAINS[0]

        def person(login: str, name: str, lab: Lab | None = None, **fields) -> Person:
            someone = Person(email=f"{login}@{domain}", name=name, lab=lab, **fields)
            someone.set_password(PASSWORD)
            someone.save()
            return someone

        def venue(series: str, days: int, tz: str, **fields) -> int:
            printed = datetime.combine(timezone.localdate() + timedelta(days), datetime.min.time())
            return actions.save_venue(
                admin,
                actions.VenueInput(
                    series=series,
                    short_name=f"{series} {printed.year}",
                    full_name=f"Demo Conference on {series}",
                    year=printed.year,
                    printed_deadline=printed.replace(hour=23, minute=59),
                    tz=tz,
                    website="https://example.org",
                    location="Ha Noi, Vietnam",
                    **fields,
                ),
            )

        admin = person("demo.admin", "Demo Admin", is_admin=True)
        lead = person("demo.lead", "Demo Lead")
        lab = Lab.objects.create(name="Demo Systems Lab", lead=lead)
        lead.lab = lab
        lead.save()
        author = person("demo.author", "Demo Author", lab)
        coauthor = person("demo.coauthor", "Demo Coauthor", lab)
        anonymous = person("demo.anonymous", "Demo Anonymous Reviewer")
        writing = person("demo.reviewer", "Demo Reviewer")
        invited = person("demo.invited", "Demo Invited")

        venues = [venue("DEMOSYS", 35, "AoE"), venue("DEMOML", 9, "PT"), venue("DEMONET", 60, "UTC+8")]
        pdf = sample_pdf(
            ["A Study of Queue Schedulers", "We assume the graph is connected.", "Results follow."]
        )
        paper_id = actions.register_paper(
            author,
            actions.PaperInput(
                title="A Study of Queue Schedulers",
                abstract="We compare **three** schedulers. The best one runs in $O(n \\log n)$.",
                keywords=["Systems", "Scheduling"],
                coauthors=[coauthor.email],
                venue_id=venues[0],
                pdf=ContentFile(pdf, name="draft.pdf"),
            ),
        )
        for reviewer in (anonymous, writing):
            participant_id = actions.invite(author, paper_id, reviewer.email, "reviewer")
            actions.respond(reviewer, participant_id, accept=True)
            done = reviewer is anonymous
            answers = REVIEW if done else {"summary": "Not finished yet."}
            actions.save_review(
                reviewer, participant_id, answers, submit=done, signed=False if done else None
            )
        actions.invite(author, paper_id, invited.email, "reviewer")
        self.stdout.write(f"Log in as demo.author@{domain} with the password {PASSWORD}")
