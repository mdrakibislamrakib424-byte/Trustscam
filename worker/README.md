# TRUSTSCAN Worker (Cloudflare Workers + R2)

worker.js is the whole server. Variables: ALLOWED_ORIGIN, SITE_BASE. R2 bucket binding: REPORTS.
Secrets: TURNSTILE_SECRET, ADMIN_TOKEN (required), GSB_KEY, TG_TOKEN, TG_SECRET (optional).
Never put secrets in any file. Public API: GET /api/check?value=...&type=url|phone|email|profile|page|app
