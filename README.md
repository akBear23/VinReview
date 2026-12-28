# VinReview

VinReview gets a paper reviewed by colleagues at VinUni before its authors submit it to a conference.
It never submits anything to a conference. The design is in [docs/PLAN.md](docs/PLAN.md) (Vietnamese)
and the product pitch in [docs/VinReview-pitch.tex](docs/VinReview-pitch.tex).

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
