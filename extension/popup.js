"use strict";
// Set this to your Worker address after deploying it (no trailing slash), e.g. https://trustscan-reports.yourname.workers.dev
const API_BASE = "";

const TEXT = {
  high: ["উচ্চ ঝুঁকি", "এই ঠিকানায় কোনো তথ্য বা টাকা দেবেন না।"],
  caution: ["সতর্ক থাকুন", "এই ঠিকানা নিয়ে অভিযোগ আছে।"],
  none: ["কোনো রিপোর্ট নেই", "এর মানে নিরাপদ নয়, নিজে যাচাই করুন।"],
  official: ["অফিসিয়াল ঠিকানা", "এটি যাচাইকৃত অফিসিয়াল ঠিকানা।"],
};

/** Only the current tab's address (without query or fragment) is sent, and only after the click. */
async function main() {
  const out = document.getElementById("out");
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  let value = "";
  try {
    const u = new URL(tab.url);
    if (!/^https?:$/.test(u.protocol)) throw new Error("unsupported");
    value = u.host + u.pathname.replace(/\/+$/, "");
  } catch (e) {
    document.getElementById("host").textContent = "";
    document.getElementById("title").textContent = "এই পেজ চেক করা যায় না";
    return;
  }
  document.getElementById("host").textContent = value;
  if (!API_BASE) { document.getElementById("title").textContent = "সেটআপ বাকি (API_BASE)"; return; }
  try {
    const res = await fetch(`${API_BASE}/api/check?type=url&value=${encodeURIComponent(value)}`);
    if (!res.ok) throw new Error("http " + res.status);
    const data = await res.json();
    const [title, note] = TEXT[data.level] || TEXT.none;
    out.className = "res " + data.level;
    document.getElementById("title").textContent = title;
    document.getElementById("note").textContent = note;
    document.getElementById("foot").textContent = "ফলাফল ইঙ্গিতমূলক, প্রমাণ নয়।";
  } catch (e) {
    document.getElementById("title").textContent = "যাচাই করা যায়নি";
  }
}
main();
