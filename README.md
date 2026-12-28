# VinReview

VinReview gets a paper reviewed by colleagues at VinUni before its authors submit it to a conference.
It never submits anything to a conference. The design is in [docs/PLAN.md](docs/PLAN.md) (Vietnamese)
and the product pitch in [docs/VinReview-pitch.tex](docs/VinReview-pitch.tex).

## Features

Every picture below shows made-up demo data from `seed_demo`.

### Pick a venue

Deadlines come from [ccfddl](https://github.com/ccfddl/ccf-deadlines) and OpenReview. A venue that is missing can be added with its
deadline. The internal schedule (draft, reviews, submission) is counted back from that date.

![List of venues open for submissions, with their deadlines](docs/screenshots/venues.png)

### Invite reviewers

Authors invite reviewers and read-only viewers. Suggestions are people who list the same topics, with the number
of papers they are reviewing now.

![Invite page with one suggested reviewer and a search box](docs/screenshots/invite.png)

Each draft version has its own list of who can open it.

![People tab: invitations, access per draft version, and upload of a new version](docs/screenshots/people.png)

### Review the PDF

A reviewer selects text to highlight and comment on it, fills in the form beside the draft, and signs with their
name or stays anonymous. The form states the limits of that anonymity.

![A reviewer highlights a sentence, fills in the review form and submits it](docs/screenshots/review.gif)

![A highlighted sentence in the draft beside the review form](docs/screenshots/draft-highlight.png)

### Read and reply

Authors see the reviews and the comments on the PDF, and reply under each review.

![An author opens the paper, reads the reviews and posts a reply](docs/screenshots/reply.gif)

### Follow your work

The author console shows how many reviews are in and what to do next.

![Author console with review scores and the next step](docs/screenshots/author-console.png)

Reviewers have their own console.

![Reviewer console with a submitted review](docs/screenshots/reviewer-console.png)

Tasks lists what is due, per venue. VinReview also emails reminders.

![Task list with due dates and completed tasks](docs/screenshots/tasks.png)

### See who opened the draft

![Access log listing who opened which draft version and when](docs/screenshots/access-log.png)

### Run a lab

A lab lead sets the schedule for new papers and how many reviews each member gives per paper, and sees who is
late.

![Lab console with schedule settings, review quotas and the lab's papers](docs/screenshots/lab.png)

## Run it on your machine

You need [uv](https://docs.astral.sh/uv/). `scripts/dev` runs a command in the project's environment,
which it keeps in `~/.venvs/vinreview`. No Docker and no root access are needed.

```sh
cp .env.example .env
scripts/dev python scripts/devdb.py start                       # PostgreSQL in ~/.local/share/vinreview
scripts/dev python manage.py migrate --database owner
scripts/dev python manage.py seed_demo                          # made-up people, venues and one paper
scripts/dev python manage.py runserver
```

Open <http://localhost:8000> and log in as `demo.author@vinuni.edu.vn` with the password
`vinreview-demo`. The other demo accounts are `demo.coauthor`, `demo.anonymous`, `demo.reviewer`,
`demo.invited`, `demo.lead` and `demo.admin`. In development, emails appear in the server's terminal.

Two jobs run outside the web server:

```sh
scripts/dev python manage.py sync_venues        # fetch real conference deadlines; about 50 minutes
scripts/dev python manage.py tick --every 60    # send due emails; /health returns 503 without it
```

To work on a second copy of the data, set `DB_NAME`. The database has to exist first:
`scripts/dev python scripts/devdb.py psql -c "CREATE DATABASE other OWNER vinreview_owner"`.

## Test it

```sh
scripts/dev pytest
scripts/dev python manage.py check
uvx ruff check . && uvx ruff format --check .
```

Tests start the development PostgreSQL if needed. Each run creates its own database and removes it.

## Deploy it

One server with Docker Compose runs nginx, the web app, the email loop, the daily venue sync and PostgreSQL.

1. Copy `.env.example` to `.env`. Set `DJANGO_DEBUG=0` and fill in every value. Also set `DB_PASSWORD`,
   `DB_OWNER_PASSWORD` and `POSTGRES_PASSWORD` to three different secrets.
2. Put `fullchain.pem` and `privkey.pem` in `deploy/certs/`.
3. Run `docker compose --env-file .env -f deploy/compose.yaml up -d --build`.
4. Create the first administrator, with an address in `ALLOWED_EMAIL_DOMAINS`:
   `docker compose --env-file .env -f deploy/compose.yaml exec web python manage.py createsuperuser`.
5. In `/admin/`, add the labs and choose their leads. People need a lab before they can register a paper.

Watch `/health` from another machine. It returns 503 when no email run has finished for 10 minutes.
Backups are not set up yet. Back up the `db` and `pdf` volumes together.
