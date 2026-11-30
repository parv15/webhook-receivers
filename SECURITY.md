# Security policy

## Reporting a vulnerability

Please report security problems privately through the repository's **Security** tab, using "Report a vulnerability". Do not open a public issue for a security problem. You will get an answer within a few days.

## What is checked automatically

- Dependabot opens pull requests for outdated and vulnerable npm, Python and Go packages, GitHub Actions and Docker base images every week.
- `npm audit`, `pip-audit` and `govulncheck` run in CI and fail the build on a known vulnerability in a dependency.
- A dependency review runs on every pull request and fails it when a new package carries a high severity advisory.
- CodeQL scans the TypeScript, Python and Go code on every push and every week.
- GitHub secret scanning and push protection stop API keys and signing secrets from being committed.
- Biome, Ruff, mypy, `go vet` and a prose check keep the code and the text consistent.

## Secrets

Every receiver and the dashboard read their secrets from environment variables. Never commit `.env`. If a signing secret or an API key is exposed, rotate it in the Sent dashboard first and then update the environment.

## Personal data

Stored events contain customer phone numbers and message text. Keep `ADMIN_TOKEN` and `DASHBOARD_PASSWORD` private, serve the receiver over HTTPS and lower `RETENTION_DAYS` when you do not need a long history.
