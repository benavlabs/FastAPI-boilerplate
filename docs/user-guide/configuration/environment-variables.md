# Environment Variables Reference

This page is the complete reference for every environment variable the boilerplate reads. `backend/.env.example` ships the ones a new project usually sets, with the same defaults; the rest are here, and a variable a project never sets keeps the default named below.

All variables are loaded from `backend/.env` at application startup via Pydantic `BaseSettings` classes: the core ones in `src/infrastructure/config/base.py`, and each feature's next to the feature ([Settings Classes](settings-classes.md)).

## Environment

```env
# Options: development, staging, production, local
ENVIRONMENT=development
```

| Variable | Default | Purpose |
|----------|---------|---------|
| `ENVIRONMENT` | `development` | Drives logging style, docs visibility, and security validation. See [Environment-Specific](environment-specific.md). |

## Database

```env
POSTGRES_USER=postgres
# Production must set this; left unset, the local stack and the app use postgres
# POSTGRES_PASSWORD=
POSTGRES_DB=postgres
# Use "localhost" without Docker
POSTGRES_SERVER=postgres
POSTGRES_PORT=5432
POSTGRES_ASYNC_PREFIX=postgresql+asyncpg://
# On by default in local and development only
CREATE_TABLES_ON_STARTUP=true
```

| Variable | Default | Purpose |
|----------|---------|---------|
| `POSTGRES_USER` | `postgres` | Database user |
| `POSTGRES_PASSWORD` | `postgres` | Database password |
| `POSTGRES_DB` | `postgres` | Database name |
| `POSTGRES_SERVER` | `localhost` | Hostname (use `postgres`, the Compose service name) |
| `POSTGRES_PORT` | `5432` | TCP port |
| `POSTGRES_ASYNC_PREFIX` | `postgresql+asyncpg://` | Driver prefix for async code (the app) |
| `CREATE_TABLES_ON_STARTUP` | `true` in local and development, `false` otherwise | Auto-create tables from models on startup; production refuses `true` |
| `POSTGRES_POOL_SIZE` | `20` | SQLAlchemy connection pool size |
| `POSTGRES_MAX_OVERFLOW` | `0` | Pool overflow connections |
| `POSTGRES_POOL_PRE_PING` | `true` | Test a pooled connection before use, replacing ones the server has dropped |
| `POSTGRES_POOL_RECYCLE` | `-1` | Discard connections older than N seconds (`-1` disables) |

If you set `DATABASE_URL` directly, it overrides the constructed URL — use it whenever the connection needs more than host/port/credentials, such as a managed provider that requires TLS:

```env
DATABASE_URL=postgresql+asyncpg://user:password@host.example.com/dbname?ssl=require
```

The URL must use the `postgresql+asyncpg://` prefix, and query parameters are passed to `asyncpg` (which spells TLS `ssl=require`, not libpq's `sslmode=require`). The [production validator](../production.md#the-production-validator) reads the credentials out of the URL, so the `POSTGRES_*` variables can keep their defaults. See [Neon](../database/neon.md) for a full walkthrough with a serverless provider.

## Cache

```env
CACHE_ENABLED=true
# The cache.backend the project was generated with
CACHE_BACKEND=redis

# Client-side cache (Cache-Control headers)
CLIENT_CACHE_ENABLED=true
CLIENT_CACHE_MAX_AGE=60
```

### Redis backend

```env
# Use "localhost" without Docker
CACHE_REDIS_HOST=redis
CACHE_REDIS_PORT=6379
CACHE_REDIS_DB=0
CACHE_REDIS_PASSWORD=
# true when the Redis speaks TLS, as a managed one usually does
CACHE_REDIS_SSL=false
CACHE_REDIS_CONNECT_TIMEOUT=5
CACHE_REDIS_POOL_SIZE=10
```

### Memcached backend

In a project generated with `cache.backend=memcached`, whose `.env.example` is the only one that
has them:

```env
CACHE_MEMCACHED_HOST=localhost
CACHE_MEMCACHED_PORT=11211
CACHE_MEMCACHED_POOL_SIZE=10
CACHE_MEMCACHED_CONNECT_TIMEOUT=5
```

## Rate Limiting

Provided by `crudauth`, counting in Redis, the database or memory, as `RATE_LIMITER_BACKEND` says.
Limits are resolved per request from the user's tier and path, falling back to the defaults below,
and each path keeps its own counter.

```env
RATE_LIMITER_ENABLED=true
# redis, or database (shared), or memory (per process, single worker only)
RATE_LIMITER_BACKEND=redis
DEFAULT_RATE_LIMIT_LIMIT=100
DEFAULT_RATE_LIMIT_PERIOD=60
```

### Redis backend

```env
RATE_LIMITER_REDIS_HOST=redis
RATE_LIMITER_REDIS_PORT=6379
# Separate DB from cache (DB 0)
RATE_LIMITER_REDIS_DB=1
RATE_LIMITER_REDIS_PASSWORD=
# true when the Redis speaks TLS
RATE_LIMITER_REDIS_SSL=false
RATE_LIMITER_REDIS_CONNECT_TIMEOUT=5
RATE_LIMITER_REDIS_POOL_SIZE=10
```

## Email

```env
# console, or "smtp"
EMAIL_BACKEND=console
EMAIL_FROM=no-reply@localhost
EMAIL_FROM_NAME=
FRONTEND_URL=http://localhost:3000
```

| Variable | Default | Purpose |
|----------|---------|---------|
| `EMAIL_BACKEND` | `console` | `console` logs each message and sends nothing; `smtp` delivers. Production refuses `console` |
| `EMAIL_FROM` | `no-reply@localhost` | The address the account emails come from |
| `EMAIL_FROM_NAME` | empty | The display name beside it |
| `FRONTEND_URL` | `http://localhost:3000` | Your frontend, which the recovery links point at. Production refuses an empty or `localhost` value and one that isn't `https://`; staging warns on one that isn't `https://` |

### SMTP

```env
EMAIL_SMTP_HOST=
EMAIL_SMTP_PORT=587
EMAIL_SMTP_USER=
EMAIL_SMTP_PASSWORD=
EMAIL_SMTP_STARTTLS=true
EMAIL_SMTP_TIMEOUT_SECONDS=10
```

`EMAIL_BACKEND=smtp` with no `EMAIL_SMTP_HOST` is refused by name when the sender is built.
`EMAIL_SMTP_STARTTLS` verifies the server's certificate and hostname, so a server presenting a
self-signed certificate is refused rather than trusted; turn it off only for a relay on a network
you own. With the taskiq feature present, delivery is enqueued as the `email:send` task and a worker
does the sending, so no request waits on the mail server. Where the broker cannot be reached, the
message is delivered from the task the sender handed it to rather than lost, and still not in the
request: a recovery route that waited for mail only when the address existed would say which
addresses do.

## Background Tasks (Taskiq)

```env
# The taskiq.broker the project was generated with
TASKIQ_BROKER_TYPE=redis
# Runs in all for a task labelled retry_on_error=True; 0 turns retries off
TASKIQ_DEFAULT_RETRY_COUNT=3
# Seconds a retry waits; 0 retries immediately, above 0 needs the scheduler
TASKIQ_RETRY_DELAY_SECONDS=0
```

### Redis broker

In a project generated with `taskiq.broker=redis`, the default, whose `.env.example` is the only
one that has them:

```env
TASKIQ_REDIS_HOST=redis
TASKIQ_REDIS_PORT=6379
# Separate DB from cache and rate limiter
TASKIQ_REDIS_DB=3
TASKIQ_REDIS_PASSWORD=
# true when the Redis speaks TLS
TASKIQ_REDIS_SSL=false
```

### RabbitMQ broker

In a project generated with `taskiq.broker=rabbitmq`, whose `.env.example` is the only one that
has them:

```env
TASKIQ_RABBITMQ_HOST=localhost
TASKIQ_RABBITMQ_PORT=5672
# Production must set these; left unset, the local stack and the app use guest/guest
# TASKIQ_RABBITMQ_USER=
# TASKIQ_RABBITMQ_PASSWORD=
TASKIQ_RABBITMQ_VHOST=/
```

## Web Server

### CORS

```env
CORS_ENABLED=true
# Comma-separated list of origins
CORS_ORIGINS=http://localhost:3000,http://localhost:5173
CORS_ALLOW_CREDENTIALS=true
CORS_ALLOW_METHODS=*
CORS_ALLOW_HEADERS=*
```

!!! danger "CORS in Production"
    Never use `*` for `CORS_ORIGINS` in production: any website could call the API from your users' browsers. The app drops `CORS_ALLOW_CREDENTIALS` while `*` is listed, so a page on another origin can't read a response to a call it made with the user's cookies — which is also why a wildcard origin can't serve a logged-in frontend. A simple cross-site request is still delivered, cookie included wherever `SameSite` allows it; the browser only withholds the response. The production security validator refuses to start with it. Specify exact domains:
    ```env
    CORS_ORIGINS=https://yourapp.com,https://www.yourapp.com
    CORS_ALLOW_METHODS=GET,POST,PUT,DELETE,PATCH
    CORS_ALLOW_HEADERS=Authorization,Content-Type
    ```

### Compression

```env
GZIP_ENABLED=true
GZIP_MINIMUM_SIZE=1000
```

### API Docs

```env
# Serve /docs even when ENVIRONMENT=production (superuser-only)
ENABLE_DOCS_IN_PRODUCTION=false
# Path prefix for the OpenAPI schema
OPENAPI_PREFIX=
```

When docs are served outside development (staging, or production with `ENABLE_DOCS_IN_PRODUCTION=true`), the built-in FastAPI docs routes are not registered — `/docs`, `/redoc`, and `/openapi.json` are only reachable through the app's own routes, which require superuser authentication.

## Authentication & Security

```env
SECRET_KEY=insecure-secret-key-change-this-in-production

# Production security validation (enabled by default in production)
PRODUCTION_SECURITY_VALIDATION_ENABLED=true

# Response security headers: HSTS outside local and development, plus the frame,
# content-type and referrer headers
SECURITY_HEADERS_ENABLED=true
```

Generate a strong key:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

### Password Policy

Enforced by crudauth wherever a password is set: registration, a reset and a change. The seed refuses
an `ADMIN_PASSWORD` these reject, naming what failed.

```env
PASSWORD_MIN_LENGTH=8
PASSWORD_REQUIRE_UPPERCASE=true
PASSWORD_REQUIRE_LOWERCASE=true
PASSWORD_REQUIRE_DIGIT=true
PASSWORD_REQUIRE_SPECIAL=true
```

### Sessions

```env
SESSION_TIMEOUT_MINUTES=30
SESSION_CLEANUP_INTERVAL_MINUTES=15
MAX_SESSIONS_PER_USER=5
SESSION_SECURE_COOKIES=true

# Failures allowed inside the window, per address and per account
LOGIN_MAX_ATTEMPTS=5
# How long failures keep counting
LOGIN_ATTEMPT_WINDOW_SECONDS=900
# First lockout, doubling each round
LOGIN_LOCKOUT_BASE_SECONDS=300
# Ceiling for the doubling
LOGIN_LOCKOUT_MAX_SECONDS=3600
# redis | database | memory
SESSION_BACKEND=redis
# On the cache Redis, apart from the cache DB so a flush won't log users out
SESSION_REDIS_DB=2
# Unset: CACHE_REDIS_SSL's
# SESSION_REDIS_SSL=false
# Optional dedicated session Redis, e.g. rediss://user:password@host:6380/0
# SESSION_REDIS_URL=

# Number of trusted reverse proxies in front of the app. crudauth uses this to
# resolve the real client IP (from X-Forwarded-For) for login lockout.
# 0 = no proxy; set 1 behind a single nginx/Caddy, 2 if Cloudflare is also in front.
TRUSTED_PROXY_HOPS=0

# Cap on a session's total life, however active it stays; unset means no cap
# SESSION_ABSOLUTE_TIMEOUT_HOURS=
# How recently a caller must have signed in to close an account, and to reach crudauth's
# set-password and MFA routes where a project mounts them; unset asks nothing, and a value
# below 1 is refused
# FRESH_SIGN_IN_SECONDS=
```

A dedicated session Redis is named either as a URL or host by host. `SESSION_REDIS_URL` wins where it
is set; otherwise these are used with `SESSION_REDIS_DB`, each falling back to the cache's
`CACHE_REDIS_*` when left unset, `SESSION_REDIS_SSL` to `CACHE_REDIS_SSL`:

```env
SESSION_REDIS_HOST=redis
SESSION_REDIS_PORT=6379
SESSION_REDIS_PASSWORD=
SESSION_REDIS_SSL=false
```

### Forwarded Headers

```env
# Which peers uvicorn accepts X-Forwarded-For and X-Forwarded-Proto from.
FORWARDED_ALLOW_IPS=172.31.240.0/24
```

`FORWARDED_ALLOW_IPS` is read by **uvicorn**, not by the app, and it decides what `request.client`
and the access logs report. Because uvicorn reads it from its own process environment, it reaches
the server through compose's `env_file` (or whatever exports it where uvicorn starts) rather than
through the app's settings — a value in `backend/.env` only applies if that file is the container's
`env_file`. `fastro make deploy nginx` writes it for you, set to `--internal-subnet`.

Leave it unset when nothing sits in front of the app. A wildcard (`*`) lets any client claim any
address, and `TRUSTED_PROXY_HOPS` then counts hops in a header the client controls.

### CSRF

```env
# Set false to disable CSRF validation in dev/test
CSRF_ENABLED=true
```

### Login Lockout

There are no env vars for login throttling. `crudauth` applies an escalating per-IP / per-identifier lockout internally and returns `429 Too Many Requests` with a `Retry-After` header once the threshold is hit. Behind a proxy, set `TRUSTED_PROXY_HOPS` (above) so the lockout keys on the real client IP rather than the proxy's.

### OAuth

```env
OAUTH_REDIRECT_BASE_URL=http://localhost:8000

# Google OAuth (leave empty to disable)
OAUTH_GOOGLE_CLIENT_ID=
OAUTH_GOOGLE_CLIENT_SECRET=

# GitHub OAuth (leave empty to disable)
OAUTH_GITHUB_CLIENT_ID=
OAUTH_GITHUB_CLIENT_SECRET=
```

## Admin Interface (SQLAdmin)

```env
# Enables the panel
ADMIN_ENABLED=true
# Where it is mounted, and the admin cookie's path
ADMIN_BASE_URL=/admin
```

## Application Metadata

```env
DEBUG=false
# APP_NAME=
APP_DESCRIPTION=Modular FastAPI starter
VERSION=0.1.0
API_CONTACT_NAME=Support
API_CONTACT_EMAIL=support@example.com
API_CONTACT_URL=
API_LICENSE_NAME=MIT
API_LICENSE_IDENTIFIER=
API_LICENSE_URL=
API_SUMMARY=
API_TERMS_OF_SERVICE=
API_TAGS_METADATA=[]
```

Unset, `APP_NAME` is the name the project was generated with: fastro writes it to
`src/infrastructure/config/project.py`. This repository has no such file, so its own default is
"FastAPI Boilerplate".

`API_SUMMARY` is the one-line summary beside the description, `API_TERMS_OF_SERVICE`,
`API_CONTACT_URL` and `API_LICENSE_URL` take URLs, `API_LICENSE_IDENTIFIER` takes an SPDX identifier
such as `MIT`, and `API_TAGS_METADATA` takes a JSON array of OpenAPI tag objects, which is left out of
the document when it does not parse.

`API_TITLE`, `API_DESCRIPTION` and `API_VERSION` override `APP_NAME`, `APP_DESCRIPTION` and
`VERSION` in the OpenAPI document. A field left empty is left out of it, so a new project names no
contact and no licence until it sets its own.

### API Settings (optional overrides)

```env
# API_PREFIX=/api
# DOCS_URL=/docs
# REDOC_URL=/redoc
# Set empty to serve no schema, which also takes /docs and /redoc with it
# OPENAPI_URL=/openapi.json
```

`API_PREFIX` must start with `/` and must not end with `/`; anything else is refused when the
settings load. It moves every API route, the OAuth routes and the `no-store` cache header with it.

## API Keys

```env
# Days of key usage rows to keep; 0 keeps every row, below 0 is refused
KEY_USAGE_RETENTION_DAYS=90
```

A row per request carries the caller's address and user agent, so the window is what bounds the
personal data the table holds. The analytics routes read no further back than what is kept. See
[how long the usage rows are kept](../authentication/api-keys.md#how-long-the-usage-rows-are-kept)
for what prunes them.

## Initial Setup

These are read by `python -m scripts.setup_initial_data`:

```env
ADMIN_NAME=Admin User
ADMIN_EMAIL=admin@example.com
ADMIN_USERNAME=admin
ADMIN_PASSWORD=Change-Me-Now-1!
```

The default tier name is also configurable (defaults to `free`):

```env
DEFAULT_TIER_NAME=free
```

With the tiers feature, every new account is given this tier: one made on the signup route, and
one a provider's first sign-in makes. While no tier has this name, or the one that had it is
deleted, a new account has no tier.

## Logging

```env
LOG_LEVEL=INFO
# Console only: simple | detailed | structured | json; empty = the environment's default
LOG_FORMAT=
LOG_CONSOLE_ENABLED=true
LOG_FILE_ENABLED=false
LOG_FILE_PATH=logs/app.log
# 10 MB
LOG_FILE_MAX_SIZE=10485760
LOG_FILE_BACKUP_COUNT=5
LOG_DEVELOPMENT_VERBOSE=true
LOG_PRODUCTION_OPTIMIZE=true
```

`LOG_FORMAT` names the console format only; a log file is written in its environment's own format,
which is what a collector reading it expects. A value no formatter implements is refused when the
settings load.

## Production Security Checklist

Before deploying to production:

1. Generate a strong `SECRET_KEY` (at least 64 bytes of entropy)
2. Use unique passwords for the database and every Redis instance
3. Use separate Redis databases for each service (`CACHE_REDIS_DB=0`, `RATE_LIMITER_REDIS_DB=1`, `TASKIQ_REDIS_DB=3`)
4. Restrict `CORS_ORIGINS` to your real domains (no `*`)
5. Set strong admin credentials (`ADMIN_USERNAME`, `ADMIN_PASSWORD`)
6. Review session timeouts for your security posture
7. Set `ENVIRONMENT=production` to enable the security validator
8. If using RabbitMQ, replace the `guest/guest` defaults

## Troubleshooting

### Variables Not Loading

```bash
# Check the file location
ls -la backend/.env

# Make sure there are no spaces around =
grep "=" backend/.env | head -5

# Verify what Python sees
cd backend
uv run --no-sync python -c "from src.infrastructure.config.settings import get_settings; s = get_settings(); print(s.APP_NAME, s.ENVIRONMENT)"
```

### Database Connection Failed

```bash
# Linux
sudo systemctl status postgresql
psql -h localhost -U postgres -d postgres

# macOS
brew services list | grep postgresql
```

### Redis Connection Failed

```bash
redis-cli -h localhost -p 6379 ping  # should print PONG

# Linux
sudo systemctl status redis-server

# macOS
brew services list | grep redis
```

## See Also

- **[Settings Classes](settings-classes.md)** — How env vars are turned into Python settings
- **[Docker Setup](docker-setup.md)** — Compose configuration
- **[Environment-Specific](environment-specific.md)** — Recommended values per environment
