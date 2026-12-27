# Report system চালু করা (phone থেকেই হবে)

1. dash.cloudflare.com → Workers & Pages → Create → Worker (Hello World) → নাম `trustscan-reports` → Deploy।
2. Edit code → সব মুছে `worker.js`-এর লেখা paste → Deploy।
3. Storage & Databases → KV → Create namespace (`trustscan`)।
4. Worker → Settings → Bindings → Add → KV namespace → নাম **DB** → `trustscan` বেছে নাও।
5. Cloudflare → Turnstile → Add widget → hostname: `mdrakibislamrakib424-byte.github.io` → Site Key আর Secret Key পাবে।
6. Worker → Settings → Variables and Secrets:
   - Secret `TURNSTILE_SECRET` = Secret Key
   - Secret `ADMIN_TOKEN` = নিজের বানানো লম্বা password (কমপক্ষে ২৪ অক্ষর)
   - Text `ALLOWED_ORIGIN` = `https://mdrakibislamrakib424-byte.github.io`
   - Text `SITE_BASE` = `https://mdrakibislamrakib424-byte.github.io/Trustscam`
7. Repo-র `config.js`-এ Worker URL, Site Key আর email বসাও।
8. GitHub repo → Settings → Secrets → Actions: `WORKER_URL`, `ADMIN_TOKEN`।
9. `তোমার-site/admin.html` খুলে ADMIN_TOKEN দিয়ে ঢোকো।

Approve করা report পরের Action run-এ site-এ আসে (প্রতিদিন, বা Run workflow)।
