# Phone Companion — install ও ব্যবহার (বাংলা)

তোমার নিজের Realme C75-এর তথ্য তোমার website / local dashboard-এ দেখার app।
Service চললে ফোনে notification সবসময় দেখা যাবে — কিছুই লুকানো নয়।

## ১) Install

1. `PhoneCompanion.apk` ফাইলটা ফোনে নাও (WhatsApp / USB / browser download)।
2. ফাইলটায় tap করো। Android জিজ্ঞেস করলে **"Allow install from this source"**
   (এই app থেকে install-এর অনুমতি) ON করে দাও, তারপর Install।
3. "Play Protect" সতর্কতা এলে **Install anyway / More details → Install anyway** চাপো।
   এটা নিজের বানানো app, Play Store-এ নেই বলে এই সতর্কতা আসে।

## ২) প্রথম চালু ও সব permission

1. App খুলে **"সব runtime permission দাও"** বাটনে tap করে সবগুলো Allow করো
   (SMS, call log, contacts, calendar, photo/video, location, notification)।
2. **"Notification access চালু করো"** → list-এ **Phone Companion** ON করো।
   এটা ছাড়া notification website-এ আসবে না।
3. **"Accessibility চালু করো"** → **Phone Companion lock** ON করো।
   এটা শুধু website থেকে lock command পাঠালে ফোন lock করার জন্য;
   screen পড়ে না, tap/swipe করে না।
4. **"Battery optimization বন্ধ করো"** → Allow করো, নাহলে realme UI
   background service মেরে ফেলতে পারে।

### realme UI-এর বাড়তি setting (খুব জরুরি)

realme UI অনেক সময় boot-এর পর app auto-run আটকে দেয়। এগুলো ON করো:

- **Settings → Apps → Phone Companion → Auto-launch: ON**
  (কোনো কোনো version-এ: Settings → App management → Phone Companion → Auto-launch)
- **Settings → Apps → Phone Companion → Battery → Allow background activity**
  এবং **Don't optimize / Unrestricted** বেছে নাও।
- Recent apps screen-এ Phone Companion-এর card-এ **lock** আইকন দিয়ে lock করে রাখলেও
  service টিকে থাকে।

## ৩) Local dashboard (server ছাড়াই, এখনই চলবে)

1. App-এ **"▶ Start service"** চাপো।
2. App-এর নিচে "অবস্থা" অংশে ঠিকানা দেখাবে, যেমন:
   `http://192.168.1.10:8765/?pin=123456` আর আলাদা করে PIN।
3. PC/laptop-এর browser-এ ওই ঠিকানা খোলো — **ফোন আর PC একই Wi-Fi-তে থাকতে হবে।**
4. Dashboard-এ দেখবে: battery/storage/network, location (map link সহ),
   notification, ছবি/ফাইল (thumbnail + Download), SMS, call, contacts,
   calendar, installed apps।
5. PIN ছাড়া কেউ খুলতে পারবে না (ভুল PIN = 401)। PIN app-এর ভেতরেই দেখা যায়,
   অন্য কাউকে দিও না।

> Local dashboard শুধু একই Wi-Fi (LAN) থেকে চলবে, internet থেকে নয়।
> এটা http (PIN-protected), তাই নিজের বাসার Wi-Fi ছাড়া অন্য network-এ PIN শেয়ার কোরো না।

## ৪) Website-এর সঙ্গে pairing (server লাগবে)

Muse Space "Phone Dashboard"-এর কোনো সরাসরি বাইরের ঠিকানা (external endpoint) জানা নেই,
তাই app নিজে থেকে ওখানে তথ্য পাঠাতে পারে না। Pairing sync-এর জন্য একটা server লাগবে
যেটা এই protocol মানে (`POST <server>/actions`, body `{action, args}`) —
যেমন তোমার PC/VPS-এ চালানো companion server।

1. Server চালু করে তার ঠিকানা নাও (যেমন `http://192.168.1.10:8787`
   বা VPS হলে `https://তোমার-domain`)।
2. Website/server থেকে ৬ সংখ্যার pairing code নাও।
3. App-এ **Server URL** আর **pairing code** বসিয়ে **"Pair করো"** চাপো।
4. Paired হলে প্রতি ~১ মিনিটে status যাবে, website থেকে command আসবে:
   ring, lock, locate, sync (notification/file/SMS/call/contacts/calendar),
   live screen, screenshot।
5. Server URL-এ সম্ভব হলে **https** ব্যবহার করো। http শুধু নিজের LAN-এ test-এর জন্য
   (app-এ cleartext চালু রাখা হয়েছে local dashboard/LAN server-এর জন্য)।

## ৫) Restart-এর পর auto-run

- একবার **Start service** চাপলে auto-start ON হয়ে যায়। ফোন off করে on করলে,
  **প্রথম unlock-এর পর** (PIN/fingerprint দেওয়ার পর) service আর local dashboard
  নিজে নিজে চালু হবে। Unlock-এর আগে চালু হয় না — এটা Android-এর নিয়ম।
- App update হলেও (MY_PACKAGE_REPLACED) আবার চালু হবে।
- **Stop service** চাপলে auto-start OFF হয়ে যাবে; তখন restart-এ আর চালু হবে না।
- realme UI আটকে দিলে উপরের Auto-launch + Battery setting দুটো ঠিক আছে কিনা দেখো।
  Android যদি কোনো কারণে auto-start আটকায়, app crash করবে না —
  "চালু করতে tap করো" notification আসবে।

## ৬) Live screen

- App-এর **"🖥 Live screen চালু করো"** বাটন, অথবা website থেকে command এলে
  notification-এ tap করে চালু করতে হয়। **প্রতিবার consent চাইবে** ("Start now") —
  restart-এর পরও নতুন করে consent লাগবে, এটা Android-এর বাধ্যতামূলক নিয়ম।
- চালু থাকলে প্রতি ~২ সেকেন্ডে একটা frame (সর্বোচ্চ 720px চওড়া JPEG) server-এ যাবে।
  Paired না থাকলে frame শুধু ফোনেই গোনা হয়, কোথাও পাঠানো হয় না।
- Screenshot command শুধু live screen চালু থাকলেই কাজ করবে।

## সৎ সীমাবদ্ধতা (honest limits)

- **আসল ফোনে test করা হয়নি** — APK build ও signature verify করা হয়েছে,
  কিন্তু Realme C75-এ install করে চালিয়ে দেখা হয়নি। কোনো সমস্যা হলে
  app-এর "শেষ log" লাইনটা দেখে জানিও।
- Muse Space-এর বাইরের endpoint জানা নেই বলে **website sync-এর জন্য আলাদা server লাগবে**;
  local dashboard (একই Wi-Fi) server ছাড়াই এখনই চলবে।
- Installed apps-এর list শুধু local dashboard-এ আছে (protocol-এ apps-এর কোনো kind নেই)।
- File download local dashboard থেকে MediaStore দিয়ে হয়; সব ফাইল
  (যেমন অন্য app-এর private folder) দেখা যাবে না — সেজন্য "all files access" নেওয়া হয়নি।
- Accessibility দিয়ে শুধু lock হয়; remote tap/swipe v1-এ নেই।
- Banking/secure app-এর screen live screen-এ কালো দেখাতে পারে (Android-এর সুরক্ষা)।
- Debug key দিয়ে sign করা — নিজের ফোনে sideload-এর জন্য ঠিক আছে,
  Play Store-এ দেওয়ার মতো নয়।

## আবার build করতে

```bash
cd ~/workspace/phone-companion
./setup-toolchain.sh   # প্রথমবার: JDK 17 + Android SDK 34
./build.sh             # PhoneCompanion.apk তৈরি + verify
```
