# Security gap analysis — 30 Nov 2026

Scope: the AIGTM app (FastAPI + vanilla JS), as deployed on Google Cloud (Cloud Run, Cloud SQL, global HTTPS load balancer, IAP). Method: code review of `app/main.py`, `app/auth.py`, `app/compliance.py`, `app/delivery.py`, `static/app.js`, plus endpoint-by-endpoint auth check. No dynamic penetration test has been run yet.

## Already in place (verified in code)
| Control | Where | Notes |
|---|---|---|
| Session cookie: HttpOnly, Secure (when enabled), SameSite=Lax | `app/main.py:78` | Good |
| CSRF guard: state-changing requests need `x-aigtm: 1` | `app/auth.py:119` | Works with SameSite cookies |
| Password hashing: PBKDF2-SHA256, 200k iterations, per-user salt | `app/auth.py:27` | Acceptable; Argon2id is the stronger target |
| Password policy: 10+ chars, mixed case, digit | `app/compliance.py` | Good |
| Login lockout: 8 failures in 15 min | `app/compliance.py:338` | Good; per-IP/per-user limits not yet verified |
| Password change signs out other sessions | `app/main.py:233` | Good |
| Admin disable/remove revokes sessions | `app/main.py:860` | Good |
| Tenant scoping on record reads (`db.get(c.tid, …)`) | `app/db.py` | Checked on 8 sensitive endpoints |
| Share and response tokens are random (18–32 bytes, `token_urlsafe`) | `app/delivery.py:938`, `app/main.py:1315` | Not guessable |
| Security headers: nosniff, Referrer-Policy, Permissions-Policy, X-Frame-Options (DENY on app), HSTS | `app/main.py:49–59` | Good |
| Edge: HTTPS only (HTTP→HTTPS redirect), managed TLS certificate | GCP load balancer | Good |
| Access gate: IAP in front of the whole site (evolvworks.ai Google accounts only) | GCP | Pending OAuth consent screen in Console |
| Only 11 endpoints lack `ctx()`/`need()`; all are expected public ones (login, register, logout, legal, token pages) | `app/main.py` | Good |

## Gaps (ranked)
| # | Severity | Gap | Evidence | Proposed fix |
|---|---|---|---|---|
| 1 | High | **FIXED** No Content-Security-Policy | No `Content-Security-Policy` header anywhere | Add a CSP: `default-src 'self'`; no inline scripts (move the 14 `innerHTML` templates or use a nonce); `frame-ancestors 'none'` |
| 2 | High | **FIXED** (30-day expiry; withdrawal endpoint `POST /api/links/{kind}/{id}/revoke`; no UI yet) Email response and share links never expire; revocation not available | `app/delivery.py:938`, `app/main.py:1315` have no `expires` | Add expiry (e.g. 30 days) and a "revoke link" action; log each view (already partly done) |
| 3 | High | **PARTLY FIXED** (inline handlers removed; helpers escape values; spot-checked) Frontend `innerHTML` used 14 times; not every interpolated value is escaped | `static/app.js` (`esc()` exists, not applied everywhere) | Audit each `innerHTML` site; escape all user-supplied fields (signal titles, contact names, notes) |
| 4 | High | **FIXED** (30-minute idle timeout) No idle (inactivity) timeout; sessions last 14 days absolute | `app/auth.py:11` (`SESSION_DAYS = 14`) | Add a 30-minute idle timeout that rolls on activity; keep the 14-day absolute cap |
| 5 | Medium | No MFA for admins or owners | None in code | TOTP for admin/owner roles (or rely on IAP + Google 2-step for the Workspace side as an interim) |
| 6 | Medium | Sensitive API responses have no `Cache-Control: no-store` | Only the tracking pixel sets it | Add `no-store` on all `/api/*` responses and `/v/`, `/p/` pages |
| 7 | Medium | Password hashing is PBKDF2 (not Argon2id) | `app/auth.py:27` | Move to Argon2id with rehash-on-login; keep PBKDF2 verification for existing users |
| 8 | Medium | No dynamic watermark on sensitive views | Not implemented | Overlay user email (masked), time, session reference on `/v/`, `/p/` and the signal/account pages |
| 9 | Medium | Copy/print/context-menu/drag controls not implemented | Not implemented | Add CSS `user-select:none` and print CSS on sensitive views. These are deterrents only; a browser can't stop a screenshot |
| 10 | Medium | Sensitive values in browser storage | `localStorage` holds theme and market only (verified in `setPref`) | Keep as is; add a check in tests that no PII is written |
| 11 | Low | No dependency or container scanning in CI | No CI config found | Run `pip-audit` and a container scan before each deploy |
| 12 | Low | `requirements.txt` uses `>=` for `anthropic`, `openai` | `requirements.txt` | Pin exact versions and commit a lock file |
| 13 | Low | Database export by owner/admin is audited but not rate-limited or step-up protected | `app/main.py` (`/api/admin/backup/download`) | Require recent re-authentication for downloads |
| 14 | Low | Login throttling per IP not verified; no credential-stuffing alerts | `app/compliance.py:338` | Add per-IP limits and an alert on repeated failures |
| 15 | Info | Public routes (`/v/`, `/p/`, `/r/`) rely on token secrecy only | Design | Documented in Terms §4; add revocation (gap 2) |

## Limits (cannot be fully solved on the web)
- Screenshots, phone photos, screen recording and browser inspection can't be blocked by a web app. Watermarking and removing copy controls only deter casual leakage.
- Native screenshot blocking (Android FLAG_SECURE, iOS) requires a native app; not applicable to this web app.
- Any user who is allowed to see content can copy it. Controls reduce exposure but don't remove it.

## Not yet tested
Dynamic tests (XSS, CSRF, IDOR, SQLi, header checks) have not been run against the live site. Recommended next step: run these against the staging Cloud Run service (`aigtm-test`) after the fixes above.

## Changes made (fix pass 1)
- `static/app.js`, `static/index.html` (v=29): 16 inline `onclick` handlers replaced by delegated `data-close` / `data-select` listeners.
- `app/main.py`: `Content-Security-Policy` header; preview paths allow `frame-ancestors 'self'`.
- `app/delivery.py`: `LINK_DAYS=30`, `link_state()`, `revoke_link()`; dispatch and newsletter share get issue timestamps.
- `app/main.py`: `/v/`, `/p/`, `/r/` (GET and POST) refuse expired or withdrawn links; new `POST /api/links/{kind}/{rid}/revoke` (approve permission, audited).
- `app/auth.py`: `IDLE_MINUTES=30`; session `last_seen` checked and written at most once a minute.
- `app/db.py`: `ALTER TABLE sessions ADD COLUMN last_seen` migration (guarded, runs on SQLite and Postgres).
- `tests/security_controls.py`: CSP, expiry, withdrawal, idle timeout.

## Test results (local, throwaway database)
- Existing suites passing: smoke_flow, compliance, rm_workflow, approvals, admin_endpoints.
- security_controls.py: passing (CSP present; expired link refused; withdrawn link refused; 31-minute-idle session rejected).
- Browser under CSP: sign-in page, dashboard and modal Cancel/select work; no console errors on reload.

## Not yet done / residual
- Legacy shared links created before this change have no expiry timestamp and stay valid until withdrawn.
- No UI button for withdrawing a link yet (API only).
- Migration tested on SQLite only; Postgres `ALTER TABLE` path to be tested on the staging database before deploy.
- Escaping spot-checked, not exhaustively verified; dynamic XSS testing still outstanding.
- Not deployed. Not committed.
