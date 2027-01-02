# APPLY

APPLY finds pharmacist jobs outside dispensing on company careers pages: utilization management and prior authorization, medical science liaison, reimbursement, patient access, vaccines, managed care, market access and medical affairs. It scores them against the candidate's profile, fills in the applications in a real browser, and tracks what happens next. It runs on your own machine, such as a Synology NAS, and you control it from a private dashboard.

**It does not submit anything to a real employer until you turn that on** (`APPLY_LIVE_SUBMISSION=true`). Out of the box it prepares applications and stops for your approval.

## Before you rely on it

APPLY has read real job feeds from Greenhouse, Lever, Ashby and Workday. Filling in and submitting applications has been tested only against invented employer sites included in this repository, never on a real one. Real sites differ and change, so start in Assisted mode, watch the first applications in the live browser, and read the [compatibility matrix](docs/compatibility.md). Some employers and ATS vendors restrict automated access in their terms. Check before you use it there.

## Start

You need Docker with Compose, about 6 GB of disk and 4 GB of memory. For a NAS, follow [docs/synology.md](docs/synology.md).

```sh
cp .env.example .env            # set the folders, and your user and group ID
docker compose up -d --build
docker compose logs backend | grep "setup key"
```

Open `http://<address>:8085`, enter the setup key and choose a password. The overview then lists what is left: profile, resume, target companies (**Companies > Add suggested employers** is a quick start), and optionally an [Anthropic API key](docs/anthropic.md) and [Gmail](docs/gmail.md).

To rehearse the whole flow with invented employers first:

```sh
docker compose -p apply-mock --env-file mock.env -f docker-compose.yml -f docker-compose.mock.yml up -d --build
```

Open `http://127.0.0.1:8086` and add a company with the address `https://boards.greenhouse.io/acme`. Everything it finds and submits stays on your machine.

## Setting it up for someone else

One installation serves one candidate. Everything in it must be theirs: profile, resume, email address and Gmail account. Attestations, license questions and the final approval are statements made in the candidate's name, so the candidate should be the one to answer them. Two candidates need two installations, with separate folders and ports.

## How it works

| Service | Job |
|---|---|
| `frontend` | The dashboard, and the only service reachable from outside Docker |
| `backend` | API |
| `scheduler` | Daily schedule, discovery, scoring, Gmail, backups |
| `browser` | Chromium on a virtual screen, which you can watch and take over |
| `migrate` | Prepares folders and database at each start, then exits |

The database is a SQLite file in the data folder, so there is no database container. Work is queued in it, which is how a run continues after a restart.

**Modes.** *Discovery only* never opens an application. *Assisted*, the default, fills in applications and waits for your approval. *Automatic* may also submit, only in categories you allow, and only when nothing needs your judgment.

**It always stops for you** at a CAPTCHA, multi-factor sign-in, legal declarations, background, conflict and restriction questions, required demographic questions, AI-drafted answers, and anything your profile does not answer.

**It never submits twice.** The attempt is recorded before Submit is pressed. If the result is unclear, APPLY looks for a confirmation on the site and in Gmail, and then asks you. It does not press Submit again.

## Documentation

- [Synology deployment](docs/synology.md)
- [Gmail](docs/gmail.md) and [Anthropic API](docs/anthropic.md)
- [Compatibility matrix](docs/compatibility.md)
- [Security](docs/security.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Status: what is done and what is not](docs/status.md)

## Development

```sh
cd backend
uv venv --python 3.12 && uv pip install -r requirements-dev.lock
.venv/bin/playwright install chromium
.venv/bin/python -m pytest -n 4       # about 90 seconds; never contacts a real site
.venv/bin/ruff check .

cd ../frontend
npm ci && npm run build
```

Add a migration with `.venv/bin/python -m alembic revision --autogenerate -m "what changed"`.
