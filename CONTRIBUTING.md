# Contributing to Harmonia-Backend

Thank you for taking a look at Harmonia. This repository holds the API: accounts, presets, community features and the link to the AI service, in Python with FastAPI and PostgreSQL.

Harmonia is source-available under the [PolyForm Noncommercial License 1.0.0](LICENSE). By sending a contribution, you agree that it is published under that license.

## Where to start

1. Open the [issues](https://github.com/Harmonia-EIP/Harmonia-Backend/issues) and look for the `good first issue` label.
2. Leave a comment to say that you are working on it.
3. Nothing fits? Open an issue that describes the problem or the idea before you write a large change.

You do not need to write code to help: a detailed bug report, a documentation fix or a missing test is welcome.

### Reporting a bug

Please include what you did, what you expected, what happened, your system and version, and the error message or logs.

Found a security problem? Do not open a public issue: write to harmoniaeip@gmail.com.

## What we accept

- Bug fixes
- Missing tests
- Documentation fixes and translations
- Clearer error messages

What stays with the team:

- The response formats and the `error_code` values: the plugin and the website depend on them
- Authentication, deployment and production configuration
- The license

## Set up the project

Follow [Quick Start](README.md#-quick-start) in the README. The tests do not need a database.

## Before you open a pull request

```bash
ruff check .
ruff format .
pytest
```

- A bug fix comes with a test that fails without it.
- Any change to the models comes with an Alembic migration.
- Never commit a `.env` file, a password or a token.

## Send your change

1. Fork the repository and create a branch from `dev`, with a name that describes the change (`fix/...`, `feature/...`, `docs/...`).
2. Keep one subject per pull request.
3. Start commit messages with a tag: `[ADD]`, `[FIX]`, `[UPDATE]`, `[REFACTOR]`, `[TEST]` or `[DOCS]`. Example: `[FIX] clearer message when the server is down`.
4. Open the pull request **against `dev`**, not `main`: the CI refuses any other branch into `main`.
5. Explain what changes and why, how you tested it, and link the issue (`Closes #12`).

## Code style

- Ruff checks and formats the code (`ruff.toml`).
- Routes stay thin: the logic goes in `services/`, the validation in `schemas/`.
- Errors use the exceptions of `exceptions/custom_exceptions.py`, never a raw `HTTPException`.

## Review

- Ruff and the tests must pass.
- A maintainer who did not write the change reviews it, and may ask for modifications.
- We aim to give a first answer within 2 weeks.
- If we refuse a change, we explain why in the pull request.
- If we disagree, we discuss it in the pull request. Without an agreement, the maintainer in charge of the repository decides and writes down the reason.
