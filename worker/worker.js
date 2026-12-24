/**
 * TRUSTSCAN report intake - Cloudflare Worker + R2.
 *
 * POST /report            public: the website sends a report (multipart form)
 * GET  /admin/pending     private: list pending reports (add ?full=1 to include WhatsApp numbers)
 * GET  /admin/image/<id>  private: view the evidence image
 * POST /admin/delete      private: body {"ids":[...]}
 * POST /admin/purge?days=7 private: delete reports (and images) older than N days
 *
 * Bindings/secrets: REPORTS (R2 bucket), TURNSTILE_SECRET, ADMIN_TOKEN, ALLOWED_ORIGIN (var),
 * RATE (KV namespace, optional per-IP daily limit).
 */
const MAX_BODY = 400 * 1024;      // whole request
const MAX_IMAGE = 150 * 1024;     // the browser already shrinks images to ~100 KB
const DAILY_LIMIT = 10;           // reports per IP per day (needs the RATE binding)
const TYPES = ["phone", "email", "url", "profile", "page", "app"];
const CATS = ["shop", "phish", "loan", "pay", "other"];

const json = (obj, status = 200, extra = {}) =>
  new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json", ...extra } });

const clean = (s, max) => String(s ?? "").replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, max);

/** Decide what kind of thing was typed (same rules as the website). */
function detectType(raw) {
  const s = raw.trim(), low = s.toLowerCase();
  if (/^mailto:/.test(low) || /^[^\s@]+@[^\s@]+\.[a-z]{2,}$/i.test(s)) return "email";
  if (/^\+?[\d\s-]{8,}$/.test(s)) return "phone";
  if (/play\.google\.com\/store\/apps\/details/.test(low)) return "app";
  const bare = low.replace(/^https?:\/\//, "").replace(/^www\./, "");
  const host = bare.split("/")[0];
  if (/^(m\.|web\.)?(facebook|fb)\.com$/.test(host)) return "page";
  if (/^(instagram|tiktok|x|twitter|youtube|linkedin|threads)\.com$|^t\.me$/.test(host)) return "profile";
  if (/^https?:\/\//.test(low) || /^[\w-]+(\.[\w-]+)+(\/|$)/.test(low)) return "url";
  return "page";
}

function corsFor(request, env) {
  const origin = request.headers.get("Origin") || "";
  const allowed = String(env.ALLOWED_ORIGIN || "").split(",").map((s) => s.trim()).filter(Boolean);
  const ok = allowed.length === 0 || allowed.includes(origin);
  const headers = ok && origin
    ? { "Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type", "Vary": "Origin" }
    : {};
  return { ok, headers };
}

function isImage(bytes) {
  const b = bytes;
  const jpeg = b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff;
  const png = b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47;
  const webp = b[0] === 0x52 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x46 && b[8] === 0x57 && b[9] === 0x45 && b[10] === 0x42 && b[11] === 0x50;
  return jpeg || png || webp;
}

async function verifyTurnstile(token, ip, env) {
  if (!env.TURNSTILE_SECRET || !token) return false;
  const body = new URLSearchParams({ secret: env.TURNSTILE_SECRET, response: token });
  if (ip) body.set("remoteip", ip);
  const res = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", { method: "POST", body });
  const data = await res.json();
  return data.success === true;
}

async function overLimit(env, ip) {
  if (!env.RATE) return false;               // optional
  const key = `rl:${ip}:${new Date().toISOString().slice(0, 10)}`;
  const n = parseInt((await env.RATE.get(key)) || "0", 10);
  if (n >= DAILY_LIMIT) return true;
  await env.RATE.put(key, String(n + 1), { expirationTtl: 172800 });
  return false;
}

async function handleReport(request, env, cors) {
  if (!cors.ok) return json({ error: "origin" }, 403);
  const len = parseInt(request.headers.get("Content-Length") || "0", 10);
  if (len > MAX_BODY) return json({ error: "too_large" }, 413, cors.headers);
  const ip = request.headers.get("CF-Connecting-IP") || "";

  const form = await request.formData();
  if (!(await verifyTurnstile(String(form.get("token") || ""), ip, env))) return json({ error: "captcha" }, 403, cors.headers);
  if (await overLimit(env, ip)) return json({ error: "rate" }, 429, cors.headers);

  const value = clean(form.get("value"), 300);
  if (!value) return json({ error: "value" }, 400, cors.headers);
  const sentType = clean(form.get("type"), 20);
  const type = TYPES.includes(sentType) ? sentType : detectType(value);
  const catRaw = clean(form.get("cat"), 20);
  const cat = CATS.includes(catRaw) ? catRaw : "other";
  const desc = clean(form.get("desc"), 500);
  let evidence = clean(form.get("evidence"), 300);
  if (evidence && !/^https?:\/\//i.test(evidence)) evidence = "";
  const waDigits = String(form.get("whatsapp") || "").replace(/\D/g, "");
  const whatsapp = waDigits.length >= 8 && waDigits.length <= 15 ? waDigits : "";

  const id = crypto.randomUUID();
  let hasImage = false;
  const file = form.get("image");
  if (file && typeof file === "object" && file.size > 0) {
    if (file.size > MAX_IMAGE) return json({ error: "image_size" }, 413, cors.headers);
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (!isImage(bytes)) return json({ error: "image_type" }, 400, cors.headers);
    await env.REPORTS.put(`images/${id}.jpg`, bytes, { httpMetadata: { contentType: "image/jpeg" } });
    hasImage = true;
  }
  const record = { id, t: type, v: value, c: cat, d: desc, e: evidence, wa: whatsapp, img: hasImage, ts: new Date().toISOString() };
  await env.REPORTS.put(`pending/${id}.json`, JSON.stringify(record), { httpMetadata: { contentType: "application/json" } });
  return json({ ok: true, id }, 200, cors.headers);
}

function safeEqual(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function authed(request, env, url) {
  const h = request.headers.get("Authorization") || "";
  const token = h.startsWith("Bearer ") ? h.slice(7) : url.searchParams.get("token") || "";
  return Boolean(env.ADMIN_TOKEN) && token.length > 0 && safeEqual(token, env.ADMIN_TOKEN);
}

async function listPending(env) {
  const out = [];
  let cursor;
  do {
    const page = await env.REPORTS.list({ prefix: "pending/", cursor });
    out.push(...page.objects);
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor && out.length < 5000);
  return out;
}

async function handleAdmin(request, env, url) {
  if (!authed(request, env, url)) return json({ error: "unauthorized" }, 401);
  const path = url.pathname;
  if (path === "/admin/pending" && request.method === "GET") {
    const full = url.searchParams.get("full") === "1";
    const rows = [];
    for (const obj of await listPending(env)) {
      const r = await (await env.REPORTS.get(obj.key)).json();
      if (!full) delete r.wa;               // WhatsApp numbers never leave R2 by default
      rows.push(r);
    }
    return json(rows);
  }
  if (path.startsWith("/admin/image/") && request.method === "GET") {
    const id = path.slice("/admin/image/".length).replace(/[^a-f0-9-]/gi, "");
    const obj = await env.REPORTS.get(`images/${id}.jpg`);
    if (!obj) return json({ error: "not_found" }, 404);
    return new Response(obj.body, { headers: { "Content-Type": "image/jpeg" } });
  }
  if (path === "/admin/delete" && request.method === "POST") {
    const { ids } = await request.json();
    for (const raw of Array.isArray(ids) ? ids : []) {
      const id = String(raw).replace(/[^a-f0-9-]/gi, "");
      await env.REPORTS.delete(`pending/${id}.json`);
      await env.REPORTS.delete(`images/${id}.jpg`);
    }
    return json({ ok: true });
  }
  if (path === "/admin/purge" && request.method === "POST") {
    const days = Math.max(1, parseInt(url.searchParams.get("days") || "7", 10));
    const cutoff = Date.now() - days * 86400000;
    let removed = 0;
    for (const obj of await listPending(env)) {
      if (new Date(obj.uploaded).getTime() < cutoff) {
        const id = obj.key.slice("pending/".length, -".json".length);
        await env.REPORTS.delete(obj.key);
        await env.REPORTS.delete(`images/${id}.jpg`);
        removed++;
      }
    }
    return json({ ok: true, removed });
  }
  return json({ error: "not_found" }, 404);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const cors = corsFor(request, env);
    if (request.method === "OPTIONS") return new Response(null, { status: cors.ok ? 204 : 403, headers: cors.headers });
    try {
      if (url.pathname === "/report" && request.method === "POST") return await handleReport(request, env, cors);
      if (url.pathname.startsWith("/admin/")) return await handleAdmin(request, env, url);
      return json({ error: "not_found" }, 404, cors.headers);
    } catch (err) {
      return json({ error: "server_error" }, 500, cors.headers);
    }
  },
};
