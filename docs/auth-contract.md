# Accounts & authorization — contract (P1)

Status: **implemented and tested** on `feat/accounts-auth` (`backend/app/auth_api.py`, `backend/app/services/auth.py`,
`backend/tests/test_auth.py`). Backend only; the frontend still works unchanged in development (see §6 "Modes").

## 1. Model

- **Account** = backend `User` + `Credential` (email + Argon2id password hash). Registered accounts are never demo users.
- **Session** = one login on one device. The client gets two opaque random tokens:
  - `access_token` — sent as `Authorization: Bearer <token>`, valid **15 min**;
  - `refresh_token` — exchanged for a new pair, valid **30 days**, **rotated on every use**.
- The server stores only **SHA-256 hashes** of tokens; a database leak does not leak usable tokens.
- Re-using an already rotated refresh token revokes the whole session (token theft protection).
- Logout revokes the session immediately (no waiting for expiry). Logout-all revokes every session of the user.

## 2. Endpoints (`/api/auth`)

| Method | Path | Auth | Body | Success |
|---|---|---|---|---|
| `POST` | `/api/auth/register` | — | `RegisterIn` | `201` `AuthOut` |
| `POST` | `/api/auth/login` | — | `LoginIn` | `200` `AuthOut` |
| `POST` | `/api/auth/refresh` | — | `{"refresh_token": str}` | `200` `AuthOut` (new pair) |
| `POST` | `/api/auth/logout` | Bearer | — | `204` |
| `POST` | `/api/auth/logout-all` | Bearer | — | `204` |
| `GET` | `/api/auth/me` | Bearer | — | `200` `AccountOut` |
| `PATCH` | `/api/auth/me` | Bearer | `{"display_name"?: str, "timezone"?: str}` | `200` `AccountOut` |
| `DELETE` | `/api/auth/me` | Bearer | `{"password": str}` | `204` — account and all its data deleted |

`RegisterIn`: `email` (valid address, ≤ 254, stored lower-case), `password` (10–128 chars, not all one character,
not equal to the email), `display_name` (1–80, optional, default `"Student"`), `timezone` (IANA name such as
`"Asia/Almaty"`, optional, default `"UTC"`).
`LoginIn`: `email`, `password`.

`AuthOut`:
```json
{
  "account": {"user_id": 12, "email": "aigerim@example.com", "display_name": "Aigerim",
              "timezone": "Asia/Almaty", "created_at": "2026-12-02T08:00:00+00:00"},
  "tokens": {"access_token": "…", "refresh_token": "…", "token_type": "bearer",
             "access_expires_in": 900, "refresh_expires_in": 2592000}
}
```
`AccountOut` = the `account` object above.

After registering, the client uses the existing endpoints with `user_id = account.user_id` and the Bearer header,
e.g. `PUT /api/users/12/current-self`.

## 3. Ownership rules (every `/api/users/{user_id}/…` route)

| Target user | Request | Result |
|---|---|---|
| Registered account | Bearer of **that** account | allowed |
| Registered account | no Bearer | `401 auth_required` |
| Registered account | Bearer of **another** account | `404 not_found` (no hint that the id exists) |
| Legacy anonymous user (no credential) | any | development: allowed · production: `401 auth_required` |
| Demo user (`is_demo`) | any | allowed — fictional data only |
| any | invalid / expired / revoked Bearer | `401 token_invalid` / `token_expired` |

The `user_id` in the URL is **never** proof of ownership; the token decides. Nested resources (plans, tasks,
proposals, scenarios, comparisons, milestones, goals) are additionally checked to belong to that user (`404`).

Public, no account needed: `GET /api/health`, `POST /api/recovery/preview`, `GET /api/recovery/demo`, `/api/auth/*`
(register, login, refresh), demo endpoints (`/api/demo/*`) unless disabled.

## 4. Errors

All auth errors: `{"detail": "<human-readable>", "code": "<machine code>"}`.

| Status | `code` | When |
|---|---|---|
| 401 | `auth_required` | private resource without a Bearer token |
| 401 | `token_invalid` | malformed, unknown or revoked token |
| 401 | `token_expired` | access or refresh token past its expiry |
| 401 | `refresh_reused` | a rotated refresh token was used again; the session is now revoked |
| 401 | `invalid_credentials` | wrong email or password (same answer for both) |
| 403 | `password_mismatch` | wrong password on account deletion |
| 403 | `legacy_users_disabled` | `POST /api/users` (anonymous users) in production |
| 404 | `not_found` | resource does not exist or belongs to someone else |
| 409 | `email_taken` | registration with an existing email |
| 413 | `body_too_large` | any request body over the limit (64 KiB; 32 KiB for `/api/recovery/*`) |
| 422 | (list) | invalid body or query: `{"detail": [{"type", "loc", "msg"}]}`. The submitted value is never echoed back |
| 429 | `rate_limited` | too many requests; `Retry-After` header in seconds. `stage` is `"auth"` for auth endpoints, `null` elsewhere |

## 5. Rate limits (sliding window, in process memory)

| Endpoint | Limit |
|---|---|
| `register` | 5 / hour per IP |
| `login` | 10 / 5 min per IP + email, 30 / 5 min per IP |
| `refresh` | 60 / 5 min per IP |
| `POST /api/users` (legacy, development only) | 20 / hour per IP |
| `POST /api/recovery/preview` | 60 / min per IP |
| `POST /api/demo/seed`, `/api/demo/run-all`, `…/simulate-week` | 20 / hour per IP, shared |
| `POST …/whatif/compare`, `POST …/reality-check` (may call the LLM) | 60 / hour per user, shared; counted only after the ownership check passes |

Input bounds: every string and list in a request body has a maximum (short fields match their database
column, free text ≤ 2000 characters, lists ≤ 20 items, milestones ≤ 50); `NaN` and `Infinity` are refused;
`GET …/memory?limit=` is 1–500.

In-memory limits are per process: behind several workers or instances use a shared store (Redis) — documented
limitation, not needed for the pilot (single instance).

## 6. Modes (`MIRROR_ENV`)

| | `development` (default) | `production` |
|---|---|---|
| Registered accounts | token required | token required |
| Legacy anonymous users (`POST /api/users`, current frontend flow) | allowed | **disabled** (`403` / `401`) |
| Demo endpoints and demo users | on unless `MIRROR_DEMO_ENABLED=0` | **off** unless `MIRROR_DEMO_ENABLED=1` (fictional data only); when off, demo users answer `404` |
| `/docs`, `/redoc`, `/openapi.json` | on unless `MIRROR_DOCS_ENABLED=0` | **off** (`404`) unless `MIRROR_DOCS_ENABLED=1` |
| `Strict-Transport-Security` header | — | sent (serve behind HTTPS) |
| Startup | — | refuses to start with `MIRROR_AUTH_REQUIRED=0` or a development database password (`mirror`, `postgres`, `password`) |

Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and
`Referrer-Policy: no-referrer`; every `/api/*` response also carries `Cache-Control: no-store` and
`Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`.

`MIRROR_AUTH_REQUIRED=1` turns on production-strength auth in any environment.
**Do not run a public pilot without `MIRROR_ENV=production`.**

## 7. Data handling

- Stored per account: email, Argon2id hash, display name, timezone, and the study data the user enters
  (goals, levels, hours, plans, task statuses, feedback text, memory events). No phone, no real name required.
- Tokens are stored only as SHA-256 hashes; passwords only as Argon2id hashes. Nothing secret is logged.
- `DELETE /api/auth/me` (password confirmation) deletes, in one transaction: sessions, credential, profile,
  goals with states, targets and milestones, scenarios, comparisons, decisions, plans, tasks, plan revisions,
  Reality Checks, adaptation proposals and memory events. Nothing of that user remains; other users are untouched.
- Demo users are fictional, flagged `is_demo`, cannot log in, and are never mixed with accounts.

## 8. Frontend integration

1. Store tokens in memory (+ refresh token in `localStorage` or an httpOnly cookie via the Next proxy — the proxy
   option is safer). Send `Authorization: Bearer <access_token>` on every `/mirror-api/users/…` call.
2. On `401 token_expired` call `/auth/refresh` once, then retry. On `refresh_reused` / `token_invalid` log out.
3. After register: `GET /auth/me` → `user_id`, then the existing onboarding calls with that id.
4. Remove the anonymous `POST /users` path before production; keep demo mode as is.
5. Show `429` with the `Retry-After` value (any endpoint, not only auth); never reveal whether an email is
   registered on login errors.
