"use strict";
/* Community posts: photo + website link + description, then people vote Real or Scam. */
(() => {
  const base = CONFIG.REPORT_ENDPOINT.replace(/\/$/, "");
  const box = document.getElementById("posts");
  let token = "", cursor = "", loaded = false, photo = null;
  const msg = { captcha: "ক্যাপচা সম্পন্ন করুন।", url: "সঠিক website link দিন।", desc: "অন্তত ১০ অক্ষরে লিখুন।", number: "বিবরণে ফোন বা অ্যাকাউন্ট নাম্বার দেওয়া যাবে না।", image_size: "ছবিটি নেওয়া যায়নি, অন্য ছবি দিন।", image_type: "শুধু ছবি দিন।", rate: "আজকের সীমা শেষ।" };

  box.innerHTML = `<h2>সবার পোস্ট</h2><p>কোনো website আসল না নকল, জানতে পোস্ট করুন। ভোট মানুষের মতামত, প্রমাণ নয়।</p>
    <form id="pForm" class="pform">
      <input id="pUrl" placeholder="website link" required>
      <textarea id="pDesc" rows="3" maxlength="300" placeholder="কী জানতে চান বা কী হয়েছে" required></textarea>
      <label>ছবি <input id="pImg" type="file" accept="image/*" required></label>
      <p class="meta">ব্যক্তিগত তথ্য আছে এমন ছবি দেবেন না। পোস্ট সবাই দেখতে পাবে।</p>
      <div id="pCaptcha"></div>
      <button type="submit">পোস্ট করুন</button>
      <p id="pMsg" role="status"></p>
    </form>
    <div id="pList"></div><button type="button" id="pMore" hidden>আরও দেখুন</button>`;
  const $p = (id) => document.getElementById(id);
  const say = (text) => { $p("pMsg").textContent = text; };

  /* Shrink any photo to a JPEG of at most 100 KB on the phone itself. */
  async function shrink(file) {
    const bmp = await createImageBitmap(file);
    for (let side = 1200; side >= 300; side = Math.round(side * 0.75)) {
      const k = Math.min(1, side / Math.max(bmp.width, bmp.height));
      const c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(bmp.width * k)); c.height = Math.max(1, Math.round(bmp.height * k));
      const x = c.getContext("2d");
      x.fillStyle = "#fff"; x.fillRect(0, 0, c.width, c.height); x.drawImage(bmp, 0, 0, c.width, c.height);
      for (const q of [0.8, 0.6, 0.45]) {
        const blob = await new Promise((done) => c.toBlob(done, "image/jpeg", q));
        if (blob && blob.size <= 100 * 1024) return blob;
      }
    }
    throw new Error("image_size");
  }

  async function api(path, options) {
    const res = await fetch(base + path, options);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "server");
    return data;
  }
  const send = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  function card(p) {
    const a = document.createElement("article");
    a.className = "post"; a.dataset.id = p.id;
    a.innerHTML = `<img loading="lazy" alt="পোস্টের ছবি" src="${base}/posts/img/${esc(p.id)}">
      <p><b>${esc(p.url)}</b></p><p>${esc(p.desc)}</p><p class="meta">${esc(p.date.slice(0, 10))}</p>
      <div class="votes"><button type="button" data-v="real">✅ আসল <b>${Number(p.real)}</b></button><button type="button" data-v="scam">⛔ স্ক্যাম <b>${Number(p.scam)}</b></button></div>
      <button type="button" class="flag" data-v="flag">⚑ আপত্তিকর বা ভুল</button>`;
    return a;
  }

  async function load(reset) {
    if (!base) { $p("pList").textContent = "পোস্ট সিস্টেম এখনো চালু হয়নি।"; return; }
    if (reset) { cursor = ""; $p("pList").textContent = ""; }
    try {
      const data = await api("/posts" + (cursor ? "?cursor=" + encodeURIComponent(cursor) : ""));
      data.posts.forEach((p) => $p("pList").appendChild(card(p)));
      cursor = data.next || ""; $p("pMore").hidden = !cursor; loaded = true;
    } catch (e) { $p("pList").textContent = "পোস্ট আনা যায়নি।"; }
  }

  $p("pList").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-v]");
    if (!b) return;
    const post = b.closest("article");
    b.disabled = true;
    try {
      if (b.dataset.v === "flag") { await send("/posts/flag", { id: post.dataset.id }); b.textContent = "জানানো হয়েছে"; return; }
      const r = await send("/posts/vote", { id: post.dataset.id, choice: b.dataset.v });
      post.querySelectorAll(".votes button").forEach((x) => { x.querySelector("b").textContent = r[x.dataset.v]; x.setAttribute("aria-pressed", String(x === b)); });
    } catch (err) { say("ভোট জমা হয়নি।"); }
    b.disabled = false;
  });
  $p("pMore").addEventListener("click", () => load(false));
  $p("pImg").addEventListener("change", async () => {
    photo = null;
    const file = $p("pImg").files[0];
    if (!file) return;
    try { photo = await shrink(file); say("ছবি প্রস্তুত: " + Math.round(photo.size / 1024) + " KB"); } catch (e) { say(msg.image_size); }
  });
  $p("pForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!base) { say("পোস্ট সিস্টেম এখনো চালু হয়নি।"); return; }
    if (!photo) { say(msg.image_size); return; }
    const btn = e.target.querySelector("button[type=submit]");
    btn.disabled = true;
    const fd = new FormData();
    fd.append("url", $p("pUrl").value); fd.append("desc", $p("pDesc").value); fd.append("token", token);
    fd.append("image", photo, "p.jpg");
    try {
      await api("/posts", { method: "POST", body: fd });
      e.target.reset(); photo = null; say("পোস্ট হয়েছে। তালিকায় আসতে প্রায় এক মিনিট লাগতে পারে।");
    } catch (err) { say(msg[err.message] || "পোস্ট হয়নি, আবার চেষ্টা করুন।"); }
    if (window.turnstile) window.turnstile.reset();
    token = ""; btn.disabled = false;
  });

  function captcha() {
    if (!CONFIG.TURNSTILE_SITE_KEY) return;
    if (!window.turnstile || !window.turnstile.render) { setTimeout(captcha, 400); return; }
    window.turnstile.render("#pCaptcha", { sitekey: CONFIG.TURNSTILE_SITE_KEY, callback: (t) => { token = t; }, "expired-callback": () => { token = ""; } });
  }
  if (base) captcha();
  else { $p("pForm").hidden = true; }

  VIEWS.posts = ["posts"];
  ICONS.posts = "💬";
  T.bn.v_posts = "পোস্ট"; T.en.v_posts = "Posts";
  const show = showView;
  showView = (name, opts) => { show(name, opts); if (name === "posts" && !loaded) load(true); };
  renderViewTabs();
  route();
})();
