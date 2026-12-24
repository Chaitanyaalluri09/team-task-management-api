# Team Task Management API

[![CI](https://github.com/Chaitanyaalluri09/team-task-management-api/actions/workflows/ci.yml/badge.svg)](https://github.com/Chaitanyaalluri09/team-task-management-api/actions/workflows/ci.yml)

A REST API where teams manage projects, tasks and comments, and what each person may do depends on
their role in that team. It is a backend portfolio project: there is no frontend, but every endpoint
can be tried in the browser through Swagger.

**Stack:** Python 3.12, FastAPI, PostgreSQL 18, SQLAlchemy 2.0 (async), Alembic, Redis, Docker Compose,
pytest, Ruff, GitHub Actions

**Highlights**

- Role-based access control, checked against the database on every request
- Short-lived JWT access tokens, and refresh tokens that rotate and detect reuse
- Row locks for operations that could conflict, with tests that run them at the same time
- Filtering, sorting and cursor pagination that do not skip or repeat rows
- Indexes and a cache chosen by measuring, including what was [not worth adding](docs/PERFORMANCE.md)
- 152 tests on real PostgreSQL and Redis, covering 99% of the lines and branches in `app/`

## Quick start

You need [Docker](https://docs.docker.com/get-started/get-docker/) with Compose. Ports 8000, 5432 and
6379 must be free.

1. Get the code and create the settings file:

   ```
   git clone https://github.com/Chaitanyaalluri09/team-task-management-api.git
   cd team-task-management-api
   cp .env.example .env
   ```

2. Generate a key:

   ```
   docker run --rm python:3.12.16-slim python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

   In `.env`, set `JWT_SECRET_KEY` to that key and `POSTGRES_PASSWORD` to a password of your own.

3. Start everything:

   ```
   docker compose up
   ```

   This builds the image, starts PostgreSQL and Redis, applies the migrations and starts the API.

4. Open <http://127.0.0.1:8000/docs>. Register a user, log in, and paste the `access_token` into
   **Authorize**.

To make a user a global admin, run this in a second terminal. It offers to create the user if the email
is new.

```
docker compose exec api python -m app.users.create_admin you@example.com
```

After changing the code, use `docker compose up --build`. `docker compose down` stops everything and
keeps the data; adding `-v` deletes the data too.

## Architecture

```mermaid
flowchart LR
    client([Client]) --> router
    subgraph api [FastAPI application]
        router[Router<br/>validates input] --> deps[Dependencies<br/>JWT, user, session]
        deps --> service[Service<br/>permissions, rules, commit]
    end
    service --> db[(PostgreSQL)]
    service -. task counts .-> redis[(Redis)]
```

The code is one application, grouped by feature:

```
app/
  core/       settings, database, security, pagination, cache
  auth/       registration, login, refresh tokens
  users/      profiles, admin actions, create_admin script
  teams/      teams, members, the shared permission check
  projects/   projects, archiving, task counts
  tasks/      tasks, filters, comments
migrations/   Alembic migrations
scripts/      data generator and performance measurements
tests/
```

### Data model

```mermaid
erDiagram
    users ||--o{ refresh_tokens : has
    users ||--o{ team_memberships : joins
    teams ||--o{ team_memberships : has
    teams ||--o{ projects : owns
    projects ||--o{ tasks : contains
    users |o--o{ tasks : "is assigned"
    tasks ||--o{ comments : has
    users ||--o{ comments : writes
```

The role is a column of `team_memberships`. Teams and tasks also record who created them.

## Permissions

Admin is a global role. Manager and member are set per team, so one person can manage one team and be a
member of another.

| Action | Admin | Manager | Member |
|---|---|---|---|
| View the team, its projects, tasks and comments | All teams | Yes | Yes |
| Manage members and roles | All teams | Yes | No |
| Create, edit and archive projects | All teams | Yes | No |
| Create tasks | All teams | Yes | Unassigned or for themselves |
| Edit or delete tasks | All teams | Yes | Tasks they created |
| Change a task's status | All teams | Yes | Tasks they created or are assigned |
| Assign tasks to other people | All teams | Yes | No |
| Add comments | All teams | Yes | Yes |
| List users, change admin and active status | Yes | No | No |

## Endpoints

All paths start with `/api/v1`. Swagger shows the full request and response formats.

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout` |
| Users | `GET /users/me`, `GET /users`, `PATCH /users/{id}` |
| Teams | `POST /teams`, `GET /teams`, `GET /teams/{id}` |
| Members | `POST /teams/{id}/members`, `PATCH` and `DELETE /teams/{id}/members/{user_id}` |
| Projects | `POST` and `GET /teams/{id}/projects`, `GET` and `PATCH /projects/{id}` |
| Tasks | `POST` and `GET /projects/{id}/tasks`, `GET`, `PATCH` and `DELETE /tasks/{id}` |
| Comments | `POST` and `GET /tasks/{id}/comments` |

`GET /health` reports that the process is running.

### Example

This assumes a registered user and a project with ID 1. Log in, then send the `access_token` with each
request (Bash; Swagger works on any system):

```bash
API=http://127.0.0.1:8000/api/v1

curl $API/auth/login -H "Content-Type: application/json" \
  -d '{"email": "asha@example.com", "password": "correct horse battery"}'

TOKEN=...   # the access_token from the response

curl $API/projects/1/tasks -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"title": "Write the README", "priority": "high", "due_date": "2027-01-15"}'
```

```json
{
  "id": 1,
  "project_id": 1,
  "title": "Write the README",
  "description": null,
  "status": "todo",
  "priority": "high",
  "due_date": "2027-01-15",
  "created_by": 1,
  "assignee_id": null,
  "created_at": "2026-12-24T08:17:14.648109Z",
  "updated_at": "2026-12-24T08:17:14.648109Z"
}
```

Task lists accept filters, a sort order and a cursor. Pass `next_cursor` from one page as `cursor` to get
the next one:

```bash
curl "$API/projects/1/tasks?status=todo&sort=due_date&limit=20" -H "Authorization: Bearer $TOKEN"
```

## Design decisions

- **404 for outsiders, 403 for members.** Someone outside a team gets the same answer for a hidden
  project as for one that does not exist. A member without enough permission gets `403`.
- **Roles are not stored in the JWT.** They are read on each request, so removing or demoting someone
  takes effect immediately. The cost is a few extra queries.
- **Refresh tokens work once.** Each use returns a new one. If an old token is used again, it may have
  been stolen, so every token from that login is revoked. Only hashes are stored.
- **Row locks protect the rules.** Two managers who demote each other at the same moment cannot leave a
  team without a manager, and a task cannot change while its project is being archived.
- **Cursors instead of offsets for tasks and comments.** Pages stay correct while rows are added or
  deleted, and later pages stay fast.
- **Redis is optional.** It caches only task counts. If it stops, the API uses PostgreSQL instead.

## Performance

Measured on one laptop with 100,000 generated tasks. The largest project has 19,824 of them.

| Database query on the largest project | Before indexes | After |
|---|---|---|
| Newest tasks | 12.13 ms | 0.10 ms |
| By creation time, page after 15,000 tasks | 6.53 ms | 0.09 ms |
| By due date, first page | 10.83 ms | 0.12 ms |

The indexes have a cost: adding 10,000 tasks took 21% longer.

Caching the task counts cut the median response time of `GET /projects/{id}` by 34% for the largest
project (26.2 to 17.3 ms, one client), but by only about 1 ms for a typical project with 140 tasks.

[docs/PERFORMANCE.md](docs/PERFORMANCE.md) has all results, the method, its limits and the commands to
repeat it.

## Development

To run the API outside Docker you need Python 3.12. In `.env`, put your password into `DATABASE_URL` as
well.

```
python -m venv .venv
.venv\Scripts\activate            # Linux and macOS: source .venv/bin/activate
pip install -r requirements-dev.txt

docker compose up -d --wait db redis
alembic upgrade head
uvicorn app.main:create_app --factory --reload
```

Naming `db` and `redis` leaves port 8000 free for this copy of the API.

```
pytest --cov
ruff check .
ruff format --check .
```

The tests build their own `taskapp_test` database with the real migrations, and use Redis database 15.
The same checks run in GitHub Actions on every push to `main` and on pull requests, together with a test
that starts the whole Docker stack.

## Out of scope

Password reset, email, file uploads, notifications, login rate limiting and cloud deployment. Rate
limiting and HTTPS would be needed before exposing this API to the internet.

## License

[MIT](LICENSE)
