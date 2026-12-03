# CollabHub API

A platform where small and medium businesses find bloggers for advertising.
Businesses create campaigns, bloggers apply, both sides agree on a contract,
the blogger publishes posts, the business approves them, and both sides leave reviews.

Django + DRF backend, KBTU. The React frontend lives in a separate repository
(`react26/endterm`) and talks to this API.

## Team (midterm)

- Danelya Mubarakova — team lead, project setup, deliverables
- Dastan — users
- Birzhan — campaigns
- Azat — contracts
- Aidana — collaborations

## Stack

Django 5.2, Django REST Framework, SimpleJWT (own login / refresh with a Redis blacklist),
Redis cache (django-redis), Celery (tasks on demand + Celery beat), PostgreSQL in production,
translations EN / RU / KK, CORS for the React app, WhiteNoise for static files.

## How to run locally

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows  (source .venv/bin/activate on Linux/macOS)
pip install -r requirements.txt
cp .env.example .env            # set COLLAB_FAKE_REDIS=True if you have no Redis
python manage.py migrate
python manage.py seed_demo      # 130 campaigns, users, applications, contracts, posts
python manage.py runserver
```

With a real Redis server:

```bash
celery -A settings worker -l info
celery -A settings beat -l info
```

Demo accounts (password `Demo1234!`): `business@collabhub.kz`, `blogger@collabhub.kz`,
admin `admin@collabhub.kz`.

## Environment variables

| Name | Meaning |
| --- | --- |
| `COLLAB_SECRET_KEY` | Django secret key, also signs JWT |
| `COLLAB_ENV_ID` | `local` (SQLite, DEBUG) or `prod` (PostgreSQL) |
| `COLLAB_ADMIN_URL` | admin path, default `admin/` |
| `COLLAB_REDIS_URL` | Redis for cache and Celery |
| `COLLAB_FAKE_REDIS` | `True` = in-memory Redis (no server, one process) |
| `COLLAB_CELERY_EAGER` | `True` = tasks run inside the request, no worker |
| `COLLAB_EXPOSE_OTP` | `True` = the email code is also returned by the API (demo) |
| `COLLAB_CORS_ORIGINS` / `COLLAB_CORS_ORIGIN_REGEXES` | allowed frontend origins |
| `COLLAB_EMAIL_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_USE_TLS` | SMTP; empty host prints emails |
| `DATABASE_URL` | PostgreSQL URL for `prod` |
| `COLLAB_ALLOWED_HOSTS`, `COLLAB_CSRF_TRUSTED_ORIGINS` | production hosts |

## Deploy (Render, free)

`render.yaml` + `build.sh` describe one web service: `gunicorn settings.wsgi --workers 1`.
Create a free PostgreSQL (Neon or Render), put its URL into `DATABASE_URL`, and set
`COLLAB_CORS_ORIGINS` to the frontend URL. The build migrates and loads demo data once.

## API

Every address starts with `/api/<app>/v1/`. Auth header: `Authorization: JWT <access>`
(or `Bearer`). Lists are paginated: `?page=2&page_size=20` and answer
`{count, page, page_size, total_pages, next, previous, results}`.

### Users — `/api/users/v1/`

| Method | Path | Who | What |
| --- | --- | --- | --- |
| POST | `auth/register` | guest | email, full_name, role, password (8+, digit, symbol) → code by email |
| POST | `auth/verify-email` | guest | email + code → access, refresh |
| POST | `auth/resend-code` | guest | new code |
| POST | `auth/login` | guest | email, password → access, refresh, user |
| POST | `auth/logout` | user | refresh goes to the Redis blacklist |
| POST | `/api/token/refresh/` | guest | refresh → new access (blacklist checked) |
| POST | `auth/password-reset`, `auth/password-reset/confirm` | guest | reset by code |
| GET/PATCH | `auth/me`, PATCH `auth/me/language` | user | own account |
| CRUD | `users`, `users/<id>/block`, `unblock` | owner / admin | accounts |
| CRUD | `niches` | read: user, write: admin | niches, names in EN/RU/KK |
| CRUD | `business-profiles`, `business-profiles/me` | business | company profile |
| CRUD | `blogger-profiles`, `me`, `search`, `<id>/niches` | blogger | blogger profile |
| CRUD | `social-accounts`, `<id>/verify` | blogger / admin | social networks |

### Campaigns (items) — `/api/campaigns/v1/`

| Method | Path | Who | What |
| --- | --- | --- | --- |
| GET | `campaigns` | anyone | public list (active; a business also sees its own) |
| GET | `campaigns/<id>` | anyone / owner | detail |
| POST | `campaigns` | business | create a draft |
| PUT/PATCH/DELETE | `campaigns/<id>` | owner | change (not closed) / soft delete |
| POST | `campaigns/<id>/activate`, `close` | owner | status changes |
| GET | `campaigns/my` | business | own campaigns, any status |
| GET | `campaigns/<id>/stats` | owner | applications by status (cached) |
| GET | `campaigns/<id>/analytics` | owner | views, likes, spent, CPM, top posts (cached) |
| GET | `campaigns/<id>/recommended-bloggers` | owner | niche match, price ≤ budget |
| GET | `campaigns/dashboard` | user | personal numbers + market breakdowns |
| GET | `campaigns/meta` | anyone | platforms, statuses, niches, ordering values |
| CRUD | `saved`, GET `saved/ids` | user | saved campaigns (favorites) with a note |

List query parameters: `search`, `niche`, `platform`, `status`, `budget_min`, `budget_max`,
`start_from`, `end_to`, `city`, `ordering` (`budget`, `start_date`, `end_date`, `created_at`,
`title`, with `-` for descending), `page`, `page_size`. Pages of the public list are cached in
Redis for 5 minutes and dropped after any change.

Campaign model: `id, title, description, platform, status, budget, start_date, end_date,
days_left, niche{id,name,slug}, company_name, business{...}, applications_count, saved_count,
my_application, is_saved, is_owner, created_at, updated_at`.

### Collaborations (applications) — `/api/collaborations/v1/`

| Method | Path | Who | What |
| --- | --- | --- | --- |
| POST | `collaborations` | blogger | apply: campaign, offered_price, message |
| GET | `collaborations`, `<id>` | participants | list / detail |
| PUT/PATCH | `collaborations/<id>` | blogger, status `sent` | change price or message |
| DELETE | `collaborations/<id>` | blogger, status `sent` | soft delete |
| POST | `<id>/accept`, `<id>/reject` | campaign owner | decision (reject needs a comment) |
| POST | `<id>/withdraw` | blogger | take back |
| GET | `my`, `incoming`, `incoming-count`, `<id>/history` | blogger / business | lists, counter, history |
| CRUD | `status-history` | read: participants, write: admin | history rows |

After `accept` a Celery task creates a draft contract (amount = offered price,
deadline = campaign end date).

### Contracts — `/api/contracts/v1/`

| Method | Path | Who | What |
| --- | --- | --- | --- |
| CRUD | `contracts` | business (draft) / both read | contracts of the user |
| POST | `<id>/agree` | blogger | draft → agreed |
| POST | `<id>/start` | business | agreed → in_progress |
| POST | `<id>/complete` | business | in_progress → completed (all posts approved) |
| POST | `<id>/cancel` | any side | with a reason, before completed |
| GET | `<id>/summary`, `my` | participants | items, sums, post progress (cached) |
| CRUD | `items` | business, draft only | contract lines; total is recalculated by Celery |

### Deliverables — `/api/deliverables/v1/`

| Method | Path | Who | What |
| --- | --- | --- | --- |
| CRUD | `deliverables` | blogger of a running contract | posts with views, likes, comments |
| POST | `<id>/approve`, `<id>/request-changes` | business | check a post |
| GET | `<id>/growth` | participants | stats by day (window function LAG) |
| CRUD | `reviews` | sides of a completed contract | rating 1–5 |
| CRUD | `snapshots` | read: participants, write: admin | daily stats |
| GET | `analytics/contracts/<id>`, `analytics/bloggers/<user_id>` | participants / users | engagement, CPM, rating |

### Celery beat (nightly / morning)

`users.cleanup_unverified_users`, `collaborations.expire_stale_collaborations`,
`campaigns.close_expired_campaigns`, `contracts.remind_contract_deadlines`,
`deliverables.snapshot_deliverable_stats`.
