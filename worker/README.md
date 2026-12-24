# TRUSTSCAN report intake (Cloudflare Worker)

Files: worker.js (the code), wrangler.toml (settings, for command-line users).
Dashboard users: create an R2 bucket named trustscan-reports, create a Worker, paste worker.js,
bind the bucket as REPORTS, add secrets TURNSTILE_SECRET and ADMIN_TOKEN, and set the variable ALLOWED_ORIGIN.
Never put the secrets in any file.
