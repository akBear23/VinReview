# Working on VinReview

Read `docs/PLAN.md` before you change behavior. Run commands as `README.md` shows, always through `scripts/dev`.

**Never give an agent a real draft, review, database dump or access log.** Use `manage.py seed_demo` or the
`world` fixture in `tests/conftest.py`. Do not put real people's names or emails in code, tests or docs.

## Rules

- `web` imports `core` and `mail`. `mail` imports `core`. `core` imports neither.
- The database stores facts. Status, lateness, load and obligations are computed. Never add a column for them.
- `core/schedule.py` is pure: no database, no clock.
- `core/gate.py` decides who sees what (`_papers` for roles, `RULES` for what each role may do). It alone writes
  the access log. No access raises `gate.NotFound`, which becomes a 404.
- Pages show paper content only from `gate.view_paper`, `view_draft`, `open_pdf` and `visible_papers`.
- Only `gate.signature()`, its list form `gate.sign()` and `ReviewView.by` turn a reviewer into text. Never show a
  reviewer's name, person id or participant id next to their review, and never show an alias next to a name.
- Totals, duties and suggestions may depend on the two numbers in `paper.review_counts`, never on which person
  submitted. Otherwise authors find an anonymous reviewer by watching what changes when somebody leaves.
- `core/actions.py` alone writes business tables. `core/venues.py` also writes venues, `mail/` writes the email log,
  and administrators edit labs, topics and forms in `/admin/`.
- User mistakes raise `ValidationError`. An uncaught one from a POST becomes a message on the previous page, or
  JSON with status 400 when the request does not accept HTML.
- Every page needs a login unless its view says `login_not_required`.
- Files loaded by a page come from `web/static`. `scripts/vendor.sh` rebuilds `web/static/vendor`.

`tests/test_boundaries.py` and `tests/test_access_matrix.py` enforce much of this. A new route must be added to
`MATRIX` in the second one.

## Where the code differs from the plan

- `render_markdown` is in `core/markup.py`, and `mail`'s functions are in `mail/outbox.py`.
- `venue.printed_deadline` is a property computed from `cutoff_utc` and `tz`, not a column.
- `paper.dates_changed_at` records when the owner last changed the dates, so that people invited later are not told
  about it.
- `person` has four profile links: homepage, Google Scholar, ORCID and LinkedIn.
- Accounts exist only for addresses in `ALLOWED_EMAIL_DOMAINS`, so reviewers and viewers must have one.
  Coauthors may have any address, but those outside the domains cannot log in.
