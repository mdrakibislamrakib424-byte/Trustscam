/**
 * TRUSTSCAN report intake - Cloudflare Worker + R2.
 *
 * POST /report            public: the website sends a report (multipart form)
 * GET  /admin/pending     private: list pending reports (add ?full=1 to include WhatsApp numbers)
 * GET  /admin/image/<id>  private: view the evidence image
 * POST /admin/delete      private: body {"ids":[...]}
 * POST /admin/purge?days=7 private: delete reports (and images) older than N days
 * GET  /api/check       public API: ?value=...&type=... -> risk level from the site data (CORS open, 200/day/IP)
 * GET  /check?host=     website only: domain age (RDAP) and Google Safe Browsing (needs GSB_KEY)
 * POST /telegram        Telegram bot webhook (needs TG_TOKEN and TG_SECRET)
 * Extra variables/secrets: SITE_BASE (the website address, no trailing slash), GSB_KEY, TG_TOKEN, TG_SECRET.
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
  if (/^\+?\d[\d\s-]{2,}$/.test(s)) return "phone";   // also short codes like 999 or 16247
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
    ? { "Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type", "Vary": "Origin" }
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

async function overLimit(env, ip, prefix = "rl", limit = DAILY_LIMIT) {
  if (!env.RATE) return false;               // optional
  const key = `${prefix}:${ip}:${new Date().toISOString().slice(0, 10)}`;
  const n = parseInt((await env.RATE.get(key)) || "0", 10);
  if (n >= limit) return true;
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

/* ---------------- lookup (same rules as the website) ---------------- */
function normalizeValue(type, raw) {
  if (type === "url") {
    const r = raw.trim().replace(/^https?:\/\//i, "").replace(/^www\./i, "").split("#")[0].split("?")[0];
    const i = r.indexOf("/");
    return (i < 0 ? r : r.slice(0, i)).toLowerCase() + (i < 0 ? "" : r.slice(i).replace(/\/+$/, ""));
  }
  let s = raw.trim().toLowerCase();
  if (type === "phone") s = s.replace(/\D/g, "").replace(/^880/, "0");
  if (type === "profile" || type === "page") {
    s = s.replace(/^https?:\/\/(www\.|m\.|web\.|mobile\.|mbasic\.)?/, "").split("#")[0];
    if (!/\/profile\.php/.test(s)) s = s.split("?")[0];
    s = s.replace(/\/+$/, "").replace(/^fb\.com\//, "facebook.com/");
  }
  if (type === "app") { const m = s.match(/[?&]id=([a-z0-9._]+)/); if (m) s = m[1]; }
  return s;
}
const shardKey = (type, v) => (type === "phone" ? v.slice(0, 3) : v.slice(0, 2));

async function siteJson(env, path) {
  if (!env.SITE_BASE) return null;
  try {
    const res = await fetch(`${env.SITE_BASE.replace(/\/$/, "")}/${path}`, { cf: { cacheTtl: 900 } });
    return res.ok ? await res.json() : [];
  } catch (e) { return null; }
}

/** Look one value up in the published data. level: official | high | caution | none | unknown */
async function checkItem(env, raw, typeHint = "") {
  const type = TYPES.includes(typeHint) ? typeHint : detectType(raw);
  const v = normalizeValue(type, raw);
  if (!v) return { type, value: "", level: "unknown", reports: 0, weight: 0, official: null };
  const [shard, official] = await Promise.all([
    siteJson(env, `data/${type}/${encodeURIComponent(shardKey(type, v))}.json`),
    siteJson(env, "data/official.json"),
  ]);
  if (shard === null) return { type, value: v, level: "unknown", reports: 0, weight: 0, official: null };
  const host = v.split("/")[0];
  const off = (Array.isArray(official) ? official : []).find((o) => o.t === type &&
    (type === "url" ? host === o.v || host.endsWith("." + o.v) : v === o.v)) || null;
  const hits = shard.filter((r) => r && (r.v === v || (type === "url" && r.v === host)));
  const weight = hits.reduce((a, r) => a + (Number(r.w) || 1), 0);
  const level = off ? "official" : weight >= 3 ? "high" : weight > 0 ? "caution" : "none";
  return { type, value: v, level, reports: hits.length, weight, official: off ? { name: off.n, value: off.v } : null };
}

async function handleApiCheck(request, env, url) {
  const open = { "Access-Control-Allow-Origin": "*" };
  const ip = request.headers.get("CF-Connecting-IP") || "";
  if (await overLimit(env, ip, "api", 200)) return json({ error: "rate" }, 429, open);
  const value = clean(url.searchParams.get("value"), 300);
  if (!value) return json({ error: "value" }, 400, open);
  const result = await checkItem(env, value, clean(url.searchParams.get("type"), 20));
  return json({ ...result, note: "indicative, not proof" }, 200, open);
}

/* ---------------- domain age + Google Safe Browsing (websites only) ---------------- */
const SHARED_PLATFORMS = new Set(["pages.dev", "vercel.app", "github.io", "blogspot.com", "netlify.app", "workers.dev",
  "wasmer.app", "weebly.com", "gitbook.io", "firebaseapp.com", "web.app", "azurewebsites.net", "herokuapp.com",
  "onrender.com", "framer.app", "framer.website", "craftum.io", "wixsite.com"]);
const TWO_PART_TLDS = new Set(["com.bd", "net.bd", "org.bd", "gov.bd", "edu.bd", "co.uk", "org.uk", "com.au", "co.in", "com.pk", "com.np"]);
function registrable(host) {
  const p = host.split(".");
  if (p.length <= 2) return host;
  return TWO_PART_TLDS.has(p.slice(-2).join(".")) ? p.slice(-3).join(".") : p.slice(-2).join(".");
}
async function domainAge(host) {
  const reg = registrable(host);
  if (SHARED_PLATFORMS.has(reg)) return null;               // a platform's age says nothing about one subdomain
  try {
    const res = await fetch(`https://rdap.org/domain/${encodeURIComponent(reg)}`, { headers: { Accept: "application/rdap+json" }, redirect: "follow" });
    if (!res.ok) return null;
    const ev = ((await res.json()).events || []).find((e) => e.eventAction === "registration");
    const created = ev ? new Date(ev.eventDate) : null;
    if (!created || isNaN(created)) return null;
    return { created: created.toISOString().slice(0, 10), age_days: Math.floor((Date.now() - created.getTime()) / 86400000) };
  } catch (e) { return null; }
}
async function safeBrowsing(host, env) {
  if (!env.GSB_KEY) return null;
  try {
    const res = await fetch(`https://safebrowsing.googleapis.com/v4/threatMatches:find?key=${encodeURIComponent(env.GSB_KEY)}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client: { clientId: "trustscan", clientVersion: "1.0" }, threatInfo: {
        threatTypes: ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE", "POTENTIALLY_HARMFUL_APPLICATION"],
        platformTypes: ["ANY_PLATFORM"], threatEntryTypes: ["URL"], threatEntries: [{ url: `http://${host}/` }] } }),
    });
    if (!res.ok) return null;
    return Boolean(((await res.json()).matches || []).length);
  } catch (e) { return null; }
}
async function handleCheck(request, env, url, cors) {
  if (!cors.ok) return json({ error: "origin" }, 403);
  const ip = request.headers.get("CF-Connecting-IP") || "";
  if (await overLimit(env, ip, "chk", 200)) return json({ error: "rate" }, 429, cors.headers);
  const host = clean(url.searchParams.get("host"), 253).toLowerCase();
  if (!/^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(host) || /^\d+(\.\d+){3}$/.test(host)) return json({ error: "host" }, 400, cors.headers);
  const [age, gsb] = await Promise.all([domainAge(host), safeBrowsing(host, env)]);
  return json({ host, created: age ? age.created : null, age_days: age ? age.age_days : null, gsb }, 200, cors.headers);
}

/* ---------------- Telegram bot ---------------- */
const BOT_HELP = "TRUSTSCAN বট\nসন্দেহজনক লিংক, ফোন নাম্বার, ইমেইল বা পেজের নাম পাঠান। আমি জানাব এ নিয়ে রিপোর্ট আছে কি না।\nফলাফল ইঙ্গিতমূলক, প্রমাণ নয়।";
function botReply(r) {
  if (r.level === "unknown") return "এই মুহূর্তে যাচাই করা যাচ্ছে না। একটু পরে আবার চেষ্টা করুন।";
  const head = `${r.value}\n`;
  if (r.level === "official") return `${head}✓ অফিসিয়াল: ${r.official.name}`;
  if (r.level === "high") return `${head}⚠ উচ্চ ঝুঁকি: এটি প্রতারণার ঝুঁকিতে তালিকাভুক্ত। কোনো তথ্য বা টাকা দেবেন না।`;
  if (r.level === "caution") return `${head}সতর্ক থাকুন: এ নিয়ে ${r.reports}টি রিপোর্ট আছে।`;
  return `${head}কোনো রিপোর্ট পাওয়া যায়নি। এর মানে নিরাপদ নয়, নিজে যাচাই করুন।`;
}
async function handleTelegram(request, env) {
  if (!env.TG_TOKEN || !env.TG_SECRET) return json({ error: "not_configured" }, 503);
  const got = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
  if (!safeEqual(got, env.TG_SECRET)) return json({ error: "unauthorized" }, 401);
  const update = await request.json();
  const msg = update.message || update.edited_message;
  if (!msg || !msg.chat) return json({ ok: true });
  let reply;
  if (await overLimit(env, `tg${msg.chat.id}`, "tg", 100)) reply = "আজকের সীমা শেষ। কাল আবার চেষ্টা করুন।";
  else {
    const text = clean(msg.text, 300);
    reply = !text || /^\/(start|help)/.test(text) ? BOT_HELP : botReply(await checkItem(env, text));
  }
  await fetch(`https://api.telegram.org/bot${env.TG_TOKEN}/sendMessage`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: msg.chat.id, text: reply, disable_web_page_preview: true }),
  });
  return json({ ok: true });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const cors = corsFor(request, env);
    if (request.method === "OPTIONS") return new Response(null, { status: cors.ok ? 204 : 403, headers: cors.headers });
    try {
      if (url.pathname === "/report" && request.method === "POST") return await handleReport(request, env, cors);
      if (url.pathname.startsWith("/admin/")) return await handleAdmin(request, env, url);
      if (url.pathname === "/api/check" && request.method === "GET") return await handleApiCheck(request, env, url);
      if (url.pathname === "/check" && request.method === "GET") return await handleCheck(request, env, url, cors);
      if (url.pathname === "/telegram" && request.method === "POST") return await handleTelegram(request, env);
      return json({ error: "not_found" }, 404, cors.headers);
    } catch (err) {
      return json({ error: "server_error" }, 500, cors.headers);
    }
  },
};
