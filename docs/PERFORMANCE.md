# Performance

Measured with 100,000 tasks: first the database queries and their indexes, then the whole API request
with and without the Redis cache.

## Database queries

Largest project (19,824 tasks), page size 50.

| Query | Before | After | Pages read before | Pages read after |
|---|---|---|---|---|
| Newest tasks | 12.13 ms | 0.10 ms | 1,316 | 7 |
| By creation time, page after 15,000 tasks | 6.53 ms | 0.09 ms | 1,316 | 8 |
| By due date, first page | 10.83 ms | 0.12 ms | 1,316 | 52 |
| By due date, page after 15,000 tasks | 6.28 ms | 0.16 ms | 1,316 | 20 |
| One assignee's open tasks | 5.34 ms | 1.08 ms | 1,316 | 587 |
| Title search, common word | 14.60 ms | 1.25 ms | 1,316 | 67 |
| Title search, 7 matches | 14.57 ms | 14.71 ms | 1,316 | 1,317 |
| By due date, latest first | 11.46 ms | 11.00 ms | 1,316 | 1,317 |
| By priority | 12.36 ms | 12.23 ms | 1,316 | 1,317 |
| Task counts per status | 7.59 ms | 7.57 ms | 1,316 | 1,317 |
| Adding 10,000 tasks in one statement | 634.78 ms | 765.81 ms | 50,742 | 111,021 |

A typical project with about 140 tasks was already fast: its newest tasks took 0.33 ms before and
0.13 ms after.

**Before**, PostgreSQL found the project's tasks through an index on `project_id`, read all 19,824 of
them and sorted them to return one page (`Bitmap Heap Scan`, then `Sort`). **After**, the index is
already in the right order, so PostgreSQL reads only the rows it returns (`Index Scan`, no `Sort`).

## Indexes added

Migration `0006` replaces the index on `project_id` with three that also start with `project_id`.

| Index | Helps |
|---|---|
| `(project_id, created_at, id)` | Default order in both directions, and searches with many matches |
| `(project_id, coalesce(due_date, 'infinity'), id)` | Due date order, soonest first |
| `(project_id, assignee_id)` | Assignee filter, and unassigning a removed member's tasks |

**Cost:** these indexes take 7.9 MB instead of 0.7 MB, and adding 10,000 tasks took 21% longer. That is
about 0.013 ms per task, while task lists are read far more often than tasks are added.

## Indexes tested but not added

| Index | Result | Why not |
|---|---|---|
| Trigram index on `title` | Search with 7 matches: 14.57 ms to 0.89 ms | At 3.9 MB it is the largest candidate and slows inserts. Searches stay inside one project, so 15 ms is about the worst case for a project of this size |
| `(assignee_id)` alone | Assignee filter: 5.34 ms to 1.50 ms | `(project_id, assignee_id)` reached 0.94 ms |

Sorting by priority or by latest due date still reads the whole project. At 11 to 12 ms for 20,000 tasks,
another index for each is not worth its cost yet.

## Cursor compared with offset

The same page, 15,000 tasks into the project:

| | Without a matching index | With `(project_id, created_at, id)` |
|---|---|---|
| Offset | 15.98 ms, 1,351 pages | 3.86 ms, 1,071 pages |
| Cursor | 6.53 ms, 1,316 pages | 0.09 ms, 8 pages |

Even with the index, offset walks through the 15,000 skipped rows. The cursor goes straight to its
position.

## An index that was silently ignored

The first due date index changed nothing. The query used Python's `date.max` for tasks without a due
date, which asyncpg sends as PostgreSQL's `infinity`, while the index was built with `9999-12-31`.
PostgreSQL uses an expression index only when the expression is the same. The query and the index now
both use `'infinity'`, and `tests/test_task_indexes.py` checks that the index provides the order.

## Method

- **Data:** 1,000 users, 50 teams, 500 projects and 100,000 generated tasks, the same on every run. Two
  projects hold 20% and 10% of the tasks, and the rest have about 140 each. 30% of tasks have no due date.
- **Queries:** `scripts/measure.py` captures the SQL that the services send and runs it with
  `EXPLAIN (ANALYZE, BUFFERS)`. Times are the median of 7 runs, after one uncounted run to fill the cache.
- **Pages** are 8 KB blocks. They depend less on the computer than the times do.
- **Environment:** PostgreSQL 18.7 in Docker Desktop (WSL 2) on Windows 11,
  AMD Ryzen 5 5500U, 7 GB usable RAM, `shared_buffers` 128MB.

**Limits:** the data is generated, everything was in memory, and one query ran at a time. The times cover
the database only, not the whole API request. Small differences between two results are noise.

To repeat it (this deletes and rebuilds the `taskapp_perf` database):

```
python -m scripts.seed
python -m scripts.measure
```

## API requests and the Redis cache

`GET /projects/{id}` returns a project with its number of tasks per status. No index above helps that
count, so the API caches it in Redis. Response times of the whole HTTP request:

| Project | Clients | Cache | p50 | p95 | Requests/s |
|---|---|---|---|---|---|
| 19,824 tasks | 1 | off | 26.2 ms | 27.9 ms | 38 |
| 19,824 tasks | 1 | on | 17.3 ms | 24.3 ms | 56 |
| 19,824 tasks | 1 | Redis stopped | 26.2 ms | 29.0 ms | 38 |
| about 140 tasks | 1 | off | 18.7 ms | 22.3 ms | 53 |
| about 140 tasks | 1 | on | 17.7 ms | 19.3 ms | 56 |
| about 140 tasks | 1 | Redis stopped | 18.6 ms | 20.3 ms | 51 |
| 19,824 tasks | 10 | off | 73.4 ms | 102.0 ms | 133 |
| 19,824 tasks | 10 | on | 63.8 ms | 76.7 ms | 155 |
| 19,824 tasks | 10 | Redis stopped | 74.8 ms | 124.0 ms | 121 |
| about 140 tasks | 10 | off | 69.5 ms | 81.3 ms | 141 |
| about 140 tasks | 10 | on | 65.5 ms | 99.3 ms | 147 |
| about 140 tasks | 10 | Redis stopped | 69.7 ms | 114.4 ms | 136 |

- **Large project:** with one client, the cache cuts the median response time by 34%.
- **Typical project:** the difference is about 1 ms. The count is already fast, and asking Redis costs
  almost as much as asking PostgreSQL.
- **Redis stopped:** the API keeps working at about the speed it has without a cache.

**Where the time goes:** one round trip to PostgreSQL took 1.57 ms and one to Redis 1.33 ms, because both
run in Docker Desktop on Windows. A request makes several of them, to identify the user, check access
and load the project. `GET /health`, which uses no database, took 1.12 ms. For a typical project, fewer
round trips would help more than a faster query.

**Method:** `scripts/benchmark.py` starts one API process and sends requests over HTTP for 3 seconds per
row, after a warm-up. The client, the API, PostgreSQL and Redis shared one laptop. In a second run, every
median was within 6 ms of the first (within 1 ms with one client), but p95 with 10 clients varied by up to
43 ms, so those values are only a rough guide.

To repeat it (this stops and restarts the project's Redis container):

```
python -m scripts.seed
python -m scripts.benchmark
```
