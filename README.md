<div align="center">

# Azazel

**An AI teammate that triages your GitHub issues.**

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)

</div>

Label an issue `azazel` and it reads your code, searches past issues, and replies with the likely
cause, the files involved, possible duplicates and a difficulty estimate. Then it labels the issue.
Have a follow-up question? Comment `/azazel <question>`.

It is **read-only by design**: it can comment and label, but it can never change your code.

<!-- TODO: demo GIF -->

## Example

Someone opens an issue:

> **Support days in durations**
>
> Would be great if I could write "2d3h" instead of working out 51h myself. [...]

Azazel replies (shortened, [full comment here](https://github.com/uttkarzsh/roman-num-azazel/issues/7)):

> **Likely cause**
> The `_UNIT_SECONDS` dictionary (line 5) and the `_DURATION` regex (line 6) in
> `textkit/durations.py` only define `h`, `m`, `s` units. There's also a bug where minutes are mapped
> to 3600 seconds instead of 60.
>
> **Relevant files**
> - `textkit/durations.py` (lines 1-28) - main implementation
> - `tests/test_durations.py` (lines 1-37) - tests that would need extending
>
> **Possible duplicates** none
>
> **Difficulty** easy

It also added the `enhancement` label, and that extra bug it mentions is real.

## Features

- **Finds the code behind an issue**, with file paths and line numbers
- **Looks for duplicates** among your existing issues
- **Applies labels** from a fixed list: `bug`, `enhancement`, `question`, `documentation`,
  `duplicate`, `needs-info`
- **Answers follow-up questions** using the whole issue thread
- **Works with any OpenAI-compatible model** that supports tool calling
- **Keeps a full record** of every run, so you can see why it said what it said

## Getting started

You need Python 3.12+, [uv](https://docs.astral.sh/uv/), git, and an API key for an OpenAI-compatible
provider such as OpenAI or OpenRouter.

```bash
git clone https://github.com/uttkarzsh/azazel.git
cd azazel
uv sync
cp .env.example .env   # then add your API key and model
```

### Try it from the command line

No GitHub App needed. Triage one of the sample issues against the
[demo repo](https://github.com/uttkarzsh/roman-num-azazel):

```bash
git clone https://github.com/uttkarzsh/roman-num-azazel.git ../roman-num-azazel
uv run azazel triage evals/tasks/01-roman-subtractive.toml --repo ../roman-num-azazel
```

### Run it on your repository

1. [Create a GitHub App](https://github.com/settings/apps/new) with:
   - **Repository permissions:** Issues (read and write), Contents (read-only)
   - **Events:** Issues, Issue comment
   - **Webhook URL:** your server's `/webhook` address, or a [smee.io](https://smee.io) channel for
     local development
   - **Webhook secret:** a long random string, for example from `openssl rand -hex 32`
2. Generate a private key and save it as `azazel.private-key.pem` in the project folder.
3. Add the App ID and webhook secret to `.env`.
4. Install the App on your repository, and create the labels `azazel` and `needs-info`.
5. Start the server:

   ```bash
   uv run uvicorn azazel.server.app:app --port 8000
   ```

   For local development, forward webhooks in a second terminal:

   ```bash
   npx smee-client --url https://smee.io/<your-channel> --target http://localhost:8000/webhook
   ```

## Usage

| On an issue | What happens |
| --- | --- |
| Add the `azazel` label | Full triage |
| Comment `/azazel`, `/azazel triage` or `/azazel retry` | Full triage |
| Comment `/azazel <question>` | Answers the question, no labels |

Only people with triage access or higher can call it.

## Configuration

Set these in `.env` or as environment variables.

| Variable | Default | Description |
| --- | --- | --- |
| `AZAZEL_LLM_BASE_URL` | `https://api.openai.com/v1` | Any OpenAI-compatible endpoint |
| `AZAZEL_LLM_API_KEY` | | API key for that endpoint |
| `AZAZEL_LLM_MODEL` | | Model name; it must support tool calling |
| `AZAZEL_MAX_STEPS` | `20` | Most model calls per run |
| `AZAZEL_MAX_RUN_TOKENS` | `200000` | Token budget per run |
| `AZAZEL_GITHUB_APP_ID` | | GitHub App only |
| `AZAZEL_GITHUB_WEBHOOK_SECRET` | | GitHub App only |
| `AZAZEL_GITHUB_PRIVATE_KEY_PATH` | `azazel.private-key.pem` | GitHub App only |

## How it works

```mermaid
flowchart TD
    A["Issue labeled or /azazel comment"] -->|signed webhook| B["FastAPI server"]
    B -->|verify, deduplicate, store| C[("SQLite")]
    B --> D["Background job"]
    D -->|check role, clone repo| E["Agent loop"]
    E <-->|tool calls| F["Read-only tools: files, code search, commits, issues"]
    E <--> G["LLM"]
    E -->|final answer| H["Plain code posts the comment and labels"]
```

Azazel is a small tool-calling loop with no agent framework. The model decides what to read next
until it has an answer. It never writes anything itself: ordinary code checks the answer, posts the
comment and applies the labels.

## Security

Anyone can write an issue, so Azazel treats issue text as untrusted. The limits are enforced in code,
not just in the prompt:

- **Read-only tools.** No shell, no code execution, no pushes.
- **Confined file access.** It cannot leave the cloned repository or read `.git`, even through
  symlinks.
- **Label allowlist.** Labels outside the fixed list are dropped, whatever the model writes.
- **Verified webhooks.** Every request needs a valid signature, and repeat deliveries are ignored.
- **Hard limits** on steps, tokens and search time for every run.

## Evaluation

Azazel is measured on nine realistic issues against a
[demo repo](https://github.com/uttkarzsh/roman-num-azazel) with five planted bugs. Labels, files and
duplicates are checked exactly. No model grades the output.

| Run | Model | Pass | Labels | Files | Duplicates | Avg steps | Avg tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| baseline | _coming soon_ | | | | | | |

```bash
uv run python evals/harness.py --playground ../roman-num-azazel --trials 3 --label my-run
```

## Development

```bash
uv run pytest          # no API key needed, the model is scripted
uv run ruff check .
uv run pyright
```

```
src/azazel/
  agent/    the loop and the prompts
  tools/    read-only tools the model can call
  gh/       GitHub App login, API client, webhook parsing
  server/   FastAPI app
  store/    SQLite storage
  jobs.py   runs one triage from start to finish
evals/      eval tasks and harness
```

## Limitations

- Azazel can be confidently wrong. Treat its comment as a first look, not a verdict.
- Duplicates described in very different words can be missed.
- Jobs run inside the web server, so it is built for small projects rather than heavy traffic.

## Roadmap

- [ ] Plan and fix mode: propose a change, wait for approval, open a draft pull request
- [ ] Docker sandbox for running tests
- [ ] Separate job queue and workers
- [ ] Resume interrupted runs
