# Contributing

Thank you for looking. This is a tool for one person who publishes under their own name, kept by one maintainer, so small and
clear changes have the best chance.

## Before you write code

- **A bug:** open an issue with the version, what you did, and what you saw. Leave out tokens and private posts.
- **An idea or a larger change:** open an issue first. [docs/ROADMAP.md](docs/ROADMAP.md) says what comes next.
- **A security problem:** see [SECURITY.md](SECURITY.md).

Some things stay as they are: nothing is posted without an approval, a model never decides that something is posted, and
one copy is for one person.

## Set up

You need [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/).

```bash
uv sync
uv run playwright install chromium
just preview
```

`just preview` opens http://127.0.0.1:8010 with sample data. It cannot reach an account or the network.

## Your change

1. Read [AGENTS.md](AGENTS.md). Its rules are for people too, not only for coding agents.
2. One topic per pull request, with a test. Tests never use a real account.
3. Run `just verify`. GitHub runs the same.
4. Texts a user reads follow [docs/BRAND.md](docs/BRAND.md).
5. If an AI wrote part of it, say so, and check it yourself first.

Contributions are accepted under the project's license, [AGPL-3.0](LICENSE).
