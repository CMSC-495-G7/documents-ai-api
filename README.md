# DocumentsAI API

DocumentsAI's Django Ninja API uses PostgreSQL 17 and pgvector for authenticated
document ingestion, cited answers, conversations, and streamed responses. The
included Docker Compose setup is for local development.

To check the tagged Alpha release end to end, follow [VERIFY.md](VERIFY.md).
The instructions below describe the current code, including changes made after
that release.

## Django apps

- `core`: API health checks and the migration that enables pgvector.
- `users`: workspaces, the custom `User` model (email login, `admin`/`employee`
  role), JWT sign-in (`/api/auth/*`), role checks, and the `seed_identity` command.
- `documents`: the `Document` and `Chunk` models, `storage.py` (handles
  uploaded files), and `/api/documents` (admins upload
  PDF/DOCX up to 16 MB, lists their workspace's documents).
  Each upload queues the `process_document` job (`tasks.py`), which pulls the
  text out page by page, cuts it into chunks of up to 500 words, and stores
  their embeddings in pgvector. `python manage.py search_chunks "question"`
  prints the 5 closest chunks.
- `ask`: `POST /api/ask` searches the ready documents' chunks in the user's
  workspace, skips the LLM below the similarity cutoff, and saves each answer
  with its citations. Conversation endpoints group answers and support follow-up
  questions. `POST /api/ask/stream` streams an answer as server-sent events.
  `GET /api/ask/settings` lists workspace settings; admins can change the
  answer provider, document passage count, and answer length with
  `PATCH /api/ask/settings`.

`core/llm.py` makes every LLM call. Embeddings use OpenAI. Answers use OpenAI
or Gemini, picked per workspace. `LLM_PROVIDER` in `.env` is `fake` (default, no
key, used by every test) or `openai` (needs `OPENAI_API_KEY`, plus
`GEMINI_API_KEY` to allow Gemini answers). The default OpenAI answer model is
`CHAT_MODEL=gpt-6-luna`; set `CHAT_MODEL` in `.env` to override it.

## Services

`docker compose up` starts four containers: `api` (Django), `worker` (runs
background jobs with Huey, `python manage.py run_huey`), `redis` (the job
queue) and `db` (PostgreSQL + pgvector). The worker doesn't reload code by
itself: run `docker compose restart worker` after editing job code.

## Requirements

- Docker Desktop with Docker Compose. Start Docker Desktop before running commands.
- macOS: install the [Apple Silicon or Intel edition](https://docs.docker.com/desktop/setup/install/mac-install/)
  matching your computer.
- Windows x64 (Intel or AMD): follow the [Windows installation instructions](https://docs.docker.com/desktop/setup/install/windows-install/),
  enable the WSL 2 backend, and use Linux containers. Run the commands below in PowerShell.

You do not need Python, PostgreSQL, Node.js, or a virtual environment installed
on your computer for this Docker setup. Docker chooses the Linux image for your
computer's architecture. Native Windows ARM64 has not been verified.

## Download and start

Clone this repository or download its ZIP and extract it. Open a terminal in the
API folder containing `compose.yaml`, `Dockerfile`, and `manage.py`. When using
the parent workspace, this is `documents-ai-app/documents-ai-api`.

The same command works on macOS and Windows PowerShell:

```sh
docker compose up --build
```

The first run downloads images and installs the pinned Python dependencies.
Compose waits for PostgreSQL to be healthy, then the API automatically runs all
migrations (including enabling pgvector) and starts on port 8000. Leave this
terminal open. Wait for Django's `Starting development server` message.

Open:

- [Interactive API documentation](http://127.0.0.1:8000/api/docs)
- [Health check](http://127.0.0.1:8000/api/health)
- [Database and pgvector check](http://127.0.0.1:8000/api/ready)
- [OpenAPI schema](http://127.0.0.1:8000/api/openapi.json)

### Swagger and the OpenAPI schema

Django Ninja generates Swagger UI and the OpenAPI schema from the running API;
there is no separate Swagger server to install. Start or rebuild the stack first,
then open `/api/docs` to browse operations, request schemas, and responses.
The schema at `/api/openapi.json` is generated from the code currently running.
Swagger UI's browser assets may require internet access.

To call an authenticated operation in Swagger:

1. Expand `POST /api/auth/login`, choose **Try it out**, enter a local test
   account's email and password, and execute the request.
2. Copy the `access` token from the response. Choose **Authorize** and enter
   the token in the bearer fields required for the operation (Swagger lists
   `JWTAuth`, `IsAdmin`, and `IsEmployeeOrAdmin` separately). Do not include
   the `Bearer` prefix in these fields.
3. Execute the desired endpoint. Admin-only operations still require an admin
   token; other workspace and ownership restrictions also apply.

To save a local snapshot for review or import into another tool:

```sh
curl -o openapi.json http://127.0.0.1:8000/api/openapi.json
```

On Windows PowerShell, use `curl.exe` rather than the PowerShell alias, or run
`Invoke-WebRequest http://127.0.0.1:8000/api/openapi.json -OutFile openapi.json`.
The snapshot is not automatically updated: regenerate it after changing the API.
Use the configured host port if it differs from 8000. Some clients, including
Swagger UI, may not display server-sent events incrementally; see the streaming
section below for event semantics.

The health check returns:

```json
{"status": "ok", "service": "documents-ai-api"}
```

The readiness check returns HTTP 200 with:

```json
{"status": "ok", "database": "ok", "pgvector": "ok"}
```

It returns HTTP 503 when PostgreSQL is unavailable or pgvector is missing.
The database is accessible only inside the Compose network; no host database
port is needed. Database data is stored in this stack's named PostgreSQL volume
and persists when containers are recreated.

To start in the background and wait for the services to be ready, use:

```sh
docker compose up --build --wait
docker compose ps
```

`api`, `db` and `redis` should show as healthy, and `worker` as running. A failed migration prevents the API
from starting; check `docker compose logs api` for the error.

## Test accounts and sign-in

Create the Engineering workspace with one admin and one employee for local testing:

```sh
docker compose exec api python manage.py seed_identity
```

Emails and passwords come from `SEED_*` in `.env` (defaults are in `.env.example`).
Running the command again resets the matching accounts' passwords, roles, and
workspace to those configured values. Use it only for the intended local test
accounts.
Sign in with `POST /api/auth/login`, then send `Authorization: Bearer <access>` on
other requests. Every endpoint needs a token unless it sets `auth=None`.

## Ask a question

`POST /api/ask` takes `{"question": "How many vacation days do I get?"}` and
returns the question, the answer, the model name, and the cited chunks (document
title, page or section, text, and score), best match first. It only searches
`ready` documents in the user's workspace and saves each completed question,
answer, and citation.

**Transition to conversations:** The original standalone `POST /api/ask`
flow is planned for deprecation in favor of conversation-based chat. It is
still supported, including requests without a conversation ID; no removal date
is specified. For the current UI-style flow, create a conversation with
`POST /api/ask/conversations`, then send questions to `POST /api/ask/stream`
with its `conversation_id`. The existing non-streaming `POST /api/ask` also
accepts a conversation ID. Conversation endpoints manage and retrieve
conversations; they do not themselves generate answers.

To ask follow-up questions in a conversation:

1. Call `POST /api/ask/conversations` to create an empty conversation and keep
   the returned `id`.
2. Include that ID in the question payload, for example
   `{"question": "Who is eligible?", "conversation_id": 123}`. The ID is
   optional for callers that only need a standalone answer.
3. Call `GET /api/ask/conversations/{id}` to retrieve the conversation and its
   answers in chronological order. `GET /api/ask/conversations` lists the user's
   20 most recently created conversations, newest first.

Conversations and saved answers are restricted to their owner and workspace.
For a follow-up, the API uses up to three previous turns as context to interpret
the question; retrieved document excerpts remain the evidence for the answer.
When the conversation migrations run, each existing answer is placed in its own
conversation. Existing answer links and citations remain available.

### Streaming answers

`POST /api/ask/stream` accepts the same JSON payload and authentication as
`POST /api/ask`, but returns `text/event-stream`. The UI uses this endpoint to
display an answer as it arrives. Each event has a JSON `data` field:

- `delta`: an answer fragment, for example `{"text": "Employees"}`.
- `done`: the saved answer object, including its ID, model, and citations.
- `error`: an error object with a `detail` message if the stream fails after it
  has started. A partial answer is not saved when generation fails.

Validation and retrieval errors before the stream begins use HTTP error
responses. Once streaming has begun, clients should handle an `error` event or
an interrupted stream rather than rely on the HTTP status alone. A `done`
event signals that the answer was saved successfully.

Answers come from OpenAI by default. Admins can switch their workspace to Gemini
in the UI's Settings (`PATCH /api/ask/settings`), which needs `GEMINI_API_KEY` in
`.env`. Embeddings always use OpenAI. With `LLM_PROVIDER=fake` (the default),
nothing calls out.

### Workspace chat settings

`GET /api/ask/settings` returns the answer provider, availability of each
provider, `max_context_chunks`, and `answer_length`. An admin can update one
or more fields with `PATCH /api/ask/settings`, for example:

```json
{"answer_provider": "openai", "max_context_chunks": 6, "answer_length": "concise"}
```

The passage count is an integer from 1 to 10. Set it to `null` to use the
server's `ASK_MAX_CONTEXT_CHUNKS` default (5 unless configured otherwise).
Answer length is `default`, `concise`, or `detailed`. These settings apply
across the workspace to both non-streamed and streamed answers. A provider
must be available on the server before it can be selected; changing the answer
provider does not change the embedding provider. Each control in the admin UI
has its own save button.

If the AI service fails or takes longer than `LLM_TIMEOUT_SECONDS`, a regular
request or a streaming request that has not started returns a 502. A streaming
failure after the response starts is reported as an `error` event. If the best
chunk scores below `ASK_SIMILARITY_CUTOFF`, the
LLM is skipped and the answer is `"I couldn't find this in the documents"` with
no citations.

- `GET /api/ask/history`: your last 20 questions, newest first
- `GET /api/ask/{id}`: one of your saved answers, same shape as `POST /api/ask`

To try it end to end, `samples/` has public policy PDFs to upload, and
`bash scripts/test-ask.sh` asks one answerable and one off-topic question on your
running stack.

## Check and test

With the services running, use another terminal in this same API folder:

```sh
docker compose exec api python manage.py check
docker compose exec api python manage.py makemigrations --check --dry-run
docker compose exec api python manage.py test
```

Tests create and remove a separate test database. They check the health and
readiness endpoints, API docs, database failures, and a real pgvector operation.
`ask/tests/test_workflow.py` runs the whole flow through the API (upload, processing,
ask, citation, history, file) and its failure cases, and `ask/tests/test_migrations.py`
upgrades a database that still has the old `ask_chunk` rows. Conversation,
follow-up context, streaming, and the conversation migration have additional
tests under `ask/tests/` and `core/tests/`.

### Measure test coverage

After changing dependencies, rebuild the containers with `docker compose up -d --build`.
With the services running, run the tests under coverage.py:

```sh
docker compose exec -e COVERAGE_FILE=/tmp/documentsai.coverage api coverage run --source=ask,core,documents,users manage.py test
docker compose exec -e COVERAGE_FILE=/tmp/documentsai.coverage api coverage report -m --omit="*/tests/*,*/migrations/*"
```

The report measures statement coverage for the four application packages. It
excludes test and migration files and lists lines the test run did not execute.
The coverage data is stored inside the API container under `/tmp`, so generate
and save the report before recreating the container. These commands run the
tests against a separate test database.

## Evaluate answer quality

The 20-question evaluation set and how to run it are in [evals/README.md](evals/README.md):

```sh
bash scripts/run-eval.sh
```

## Settings and troubleshooting

No `.env` file is required. To customize the defaults, copy `.env.example` once.
Keep any existing `.env` file instead of overwriting it.

macOS:

```sh
cp .env.example .env
```

Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

- **Port 8000 is occupied:** set `DOCUMENTS_AI_API_PORT=8001` in `.env`, run
  `docker compose up --build` again, and use port 8001 in the browser links.
  The API's internal port remains 8000.
- **Docker connection error:** start Docker Desktop and wait until its engine is
  running. `docker info` and `docker compose version` should both succeed.
- **Windows image/platform error:** ensure Docker Desktop is using Linux containers
  with WSL 2, rather than Windows containers.
- **API or database unhealthy:** run `docker compose logs api db`. The first build
  needs internet access to download the images and Python packages.
- **Database authentication fails after changing credentials:** the PostgreSQL
  image applies its credentials when the volume is first initialized. Restore
  the original values, or use the reset command below if you can discard the data.
- **Source or dependency changes:** Compose bind-mounts the API application
  source into the containers. The Django development server reloads API code;
  restart the worker after changing worker code. Rebuild with
  `docker compose up -d --build` after dependency or Dockerfile changes.

Compose connects the API to `db:5432` inside its network. `DJANGO_DEBUG` is enabled for local
development and API docs assets. This setup uses Django's development server and
local credentials; it is intended for development on your own computer.

## Stop, restart, and reset

Stop a foreground run with `Ctrl+C`, then remove its containers with:

```sh
docker compose down
```

This keeps the PostgreSQL volume. Restart with `docker compose up --build`;
migrations safely run again and existing data remains.

To **permanently delete this stack's database data**, stop it and remove its volume:

```sh
docker compose down --volumes
```

Quit Docker Desktop separately from its menu bar icon on macOS or system tray
icon on Windows. The React UI is a separate project and is not started by this
Compose file.
