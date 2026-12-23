# TRUSTSCAN – প্রজেক্ট ফাইল

## ফাইলগুলো কী করে
- `index.html` – সম্পূর্ণ ওয়েবসাইট (বাংলা/English, ৬টি চেকার, QR, মেসেজ বিশ্লেষক, আপিল, আইনি পেজ)
- `fetch_all.py` – সব ফ্রি উৎস থেকে ডাটা নামিয়ে `source/reports.json`-এ যোগ করে
- `build_data.py` – `source/reports.json` থেকে সাইটের ছোট ডাটা ফাইল (`data/`) বানায়
- `.github/workflows/update-data.yml` – প্রতিদিন নিজে নিজে উপরের দুটো চালায়
- `source/reports.json` – তোমার মূল ডাটা তালিকা (এখন ফাঁকা)
- `source/reports.sample.json` – নমুনা ফরম্যাট (দেখার জন্য)

## চালানোর নিয়ম (একটার পর একটা)
1. প্রজেক্ট GitHub-এ আপলোড করো।
2. টার্মিনালে: `python3 fetch_all.py` তারপর `python3 build_data.py`
3. GitHub → Settings → Pages থেকে সাইট চালু করো।

## হাতে করতে হবে
- `index.html`-এ `contact@your-domain.example` বদলে আসল ইমেইল বসাও।
- আইনি পেজের লেখা (Privacy, Terms, Disclaimer) আইনজীবীকে দিয়ে দেখাও।
- হেল্পলাইন নম্বর (999, 16247, 16167) অফিসিয়াল সাইট থেকে মিলিয়ে নাও।
- URLhaus-এর ফ্রি চাবি: auth.abuse.ch → GitHub Secrets-এ `URLHAUS_KEY` নামে রাখো।
- ডাটার উৎসের ক্রেডিট পেজ ও Google-এর "Advisory provided by Google" লাইন (Safe Browsing যোগ করার সময়)।

## রিপোর্টের ফরম্যাট
{"t":"url","v":"example.xyz","c":"ভুয়া অনলাইন শপ","d":"কী ঘটেছিল","s":"verified"}
t = phone | email | url | profile | page | app
s = verified | pending | disputed
