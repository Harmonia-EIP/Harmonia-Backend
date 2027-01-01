# Harmonia Backend API

The API behind [Harmonia](https://harmonia-eip.com), a synthesizer whose presets are generated from text. It is written in Python with **FastAPI**, **SQLAlchemy** and **PostgreSQL**.

The [plugin](https://github.com/Harmonia-EIP/Harmonia-App) and the [website](https://github.com/Harmonia-EIP/Harmonia-Web) use it for accounts, presets and community features. It is also the only way they reach the [AI server](https://github.com/Harmonia-EIP/Harmonia-AI).

---

## 🔗 Links

* 🌐 Production API: https://api.harmonia-eip.com
* 📚 API docs (Swagger): https://api.harmonia-eip.com/docs
* 📦 All Harmonia repositories: https://github.com/Harmonia-EIP

---

## 🚀 Features

| Routes | What they do |
|---|---|
| `/auth` | Sign up and sign in, with bcrypt hashing and JWT tokens |
| `/profile` | Profile, avatar, email and password, generation history, plugin colours, roles |
| `/ai` | List the models, generate a preset from a text, refine an existing preset |
| `/presets` | Save, edit and share presets, public gallery, ratings, comments and proposed versions |
| `/library` | "My presets", the same list in the plugin and on the website |
| `/friends` | Friends and friend requests |
| `/comments` | Edit or delete a comment, save a proposed version as a preset |
| `/notifications` | Notifications and their preferences |
| `/health` | State of the API and of its database |

The full list, with the request and response formats, is in the Swagger page (`/docs`).

---

## 📋 Requirements

* Python **3.11**, the version used by the CI and the Docker image
* PostgreSQL **12+**

---

## ⚡ Quick Start

```bash
git clone https://github.com/Harmonia-EIP/Harmonia-Backend.git
cd Harmonia-Backend

python -m venv .venv
source .venv/bin/activate                  # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

createdb harmoniadatabase                  # empty PostgreSQL database
cp .env.example .env                       # then fill in DATABASE_URL and JWT_SECRET
python migrate.py                          # creates or updates the schema
SEED_TEST_USERS=1 python -m seed_initial_data   # roles + test accounts (development only)
uvicorn main:app --reload
```

With PowerShell, replace the seed line with `$env:SEED_TEST_USERS=1; python -m seed_initial_data`.

The API runs on http://localhost:8000: `GET /health` checks the database, `/docs` opens the Swagger page.

The `/ai` routes also need a [Harmonia-AI](https://github.com/Harmonia-EIP/Harmonia-AI) server, at the address set in `AI_URL`. Everything else works without it.

---

## 🔧 Configuration

Variables are read from `.env` (see [.env.example](.env.example)).

| Variable | Role | Default |
|---|---|---|
| `DATABASE_URL` | PostgreSQL address | required |
| `JWT_SECRET` | Signs the tokens. 32 characters minimum, otherwise the API refuses to start | required |
| `ACCESS_TOKEN_EXPIRE_HOURS` | Lifetime of a token | `24` |
| `ALGORITHM` | JWT algorithm | `HS256` |
| `AI_URL` | Address of the Harmonia-AI server | none |
| `CORS_ORIGINS` | Websites allowed to call the API | `localhost` and `127.0.0.1`, port 5173 |
| `PUBLIC_BASE_URL` | Public address of the API, used in avatar links | empty |
| `UPLOAD_DIR` | Folder of the uploaded avatars | `uploads` |
| `LOG_LEVEL` | Log level | `INFO` |
| `RATE_LIMIT_ENABLED` | `0` turns rate limiting off | `1` |
| `FORWARDED_ALLOW_IPS` | Reverse proxy allowed to set `X-Forwarded-For` (Docker only) | `*` |
| `SEED_TEST_USERS` | `1` creates admin, staff and user test accounts. **Never in production** | `0` |

To generate a secret: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

---

## 🗂️ Project Structure

```text
main.py                 App, CORS, routers, /health
routes/                 HTTP routes, kept thin
services/               Business logic
schemas/                Request and response formats (Pydantic)
models/                 Database tables (SQLAlchemy)
database/               Connection and session
migrations/             Alembic migrations
exceptions/             Error types and their error_code
utils/                  JWT, passwords, rate limiting
tests/                  Pytest tests
migrate.py              Applies the migrations
seed_initial_data.py    Roles and test accounts
```

---

## 🗄️ Database (Alembic)

Alembic manages the schema (`migrations/`).

```bash
python migrate.py                              # up to date (run by entrypoint.sh)
alembic revision -m "add something"            # new migration, to edit
```

`migrate.py` detects a database created before Alembic and marks it as the initial schema (`0001`) before it applies the next migrations.

---

## 🛡️ Security

* Disabled accounts can no longer use the API (403 `NO_PERMISSION`).
* A password change revokes every existing token: `PUT /profile/me/password` returns the new `token`.
* Sign in gives the same answer (401) whether the account exists or not.
* Rate limiting in memory (429 `RATE_LIMITED` + `Retry-After`) on sign in, sign up, email and password changes, the AI, saved presets, comments and friend requests.
* Emails and usernames are unique, without regard to case.

---

## 🧪 Tests

```bash
pytest
ruff check . && ruff format .
```

The tests do not need a database. Only the concurrency tests do: set `TEST_DATABASE_URL` to a PostgreSQL database made for tests, otherwise they are skipped.

In the CI, `ruff format` is applied automatically and committed on the branch of the pull request.

---

## 📊 Diagrams

These diagrams date from April 2026. They do not show what was added since, such as shared presets, friends, comments and notifications: the files in `models/` are the reference.

![Database Diagram](docs/diagram-db.png)

![Class Diagram](docs/diagram-class-backend.png)

---

## 🚀 Deployment

A push on `main` starts `.github/workflows/deploy-vps.yml`: `git pull` on the server, then `docker compose up -d --build --wait`. The compose file is on the server, not in this repository.

The container waits for the database, applies the migrations, creates the roles, then starts uvicorn as a non-root user. The Docker healthcheck calls `GET /health`.

---

## 📝 License

EIP Project - Epitech 2027

---

## 👥 Support

For a bug or a question, open a GitHub issue. To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md).
