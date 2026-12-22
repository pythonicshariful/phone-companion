# Phone Companion Server — নিজের ফোনের সব তথ্য নিজের website-এ

এটা তোমার নিজের Realme C75 ফোনের জন্য backend + dashboard website।
ফোনের companion app তথ্য পাঠাবে এই server-এ, আর তুমি browser-এ dashboard খুলে
battery, notification, SMS, call, contacts, calendar, file/ছবি, location —
সব দেখতে পারবে। কোনো demo/বানানো তথ্য নেই; ফোন connect না করা পর্যন্ত সব ফাঁকা থাকবে।
v1.2: File/ছবি tab-এ ছবির preview grid + Download (সর্বশেষ ৫০ ছবি ও ২০ file
upload হয়, dedupe সহ), আর dashboard থেকে **📸 Screenshot নাও** চাপলে ফোনে
অনুমতি (consent) দিয়ে সেই মুহূর্তের একটা screenshot ছবি আসে (live stream নয়;
প্রতিবার অনুমতি লাগে, সুরক্ষিত FLAG_SECURE screen কালো আসতে পারে)।

শুধু Python 3 লাগবে, কোনো pip install লাগবে না।

## v1.3-এ যা যোগ হয়েছে (সব feature)

**দেখা:** location ইতিহাস (শেষ ৫০০ point, map link), battery ইতিহাস graph (24h),
কোন app কতক্ষণ ব্যবহার (Usage access permission লাগবে), Wi-Fi নাম, mobile data
(boot থেকে), signal, এখন চলা গান/video, clipboard (Android 10+: app সামনে
খোলা থাকলেই পড়া যায় — best effort), battery তাপমাত্রা, RAM, incoming call alert।

**Control (website থেকে):** volume set/up/down, silent/vibrate/normal (silent-এ
DND access লাগতে পারে), torch on/off, vibrate, alarm বাজানো/থামানো, SMS পাঠানো,
call করা, ফোনে notification/message পাঠানো, app/link খোলা, brightness
(Write settings permission লাগবে), ফোনের file delete (ফোনে অনুমতি চাইতে পারে),
website থেকে file পাঠালে ফোনের Downloads-এ save, call reject।

**Camera/mic:** website থেকে সামনে/পেছনের camera ছবি আর ১০ সেকেন্ড mic record —
চলার সময় ফোনে notification দেখা যাবে; ছবি/record File tab-এ preview/play/download।

**Android-এর সীমা:** Wi-Fi/Bluetooth/airplane সরাসরি toggle করা যায় না —
website বাটন চাপলে ফোনে panel/settings খুলবে, সেখান থেকে বদলাতে হবে।
WhatsApp/Facebook-এর ভেতরের chat পড়া যায় না (শুধু notification), ফোন unlock
করা যায় না, banking screen screenshot কালো আসতে পারে।

**নতুন permission:** app-এর "সব runtime permission" বাটনে camera, mic, SMS
পাঠানো, call, phone state, Bluetooth যোগ হয়েছে। আলাদা বাটন আছে Usage access,
Write settings আর Do Not Disturb access-এর জন্য। v1.2-এর উপরেই install করো।

## Windows PC-তে চালানো (সবচেয়ে সহজ, একই Wi-Fi)

1. PC-তে Python 3 install করো (python.org থেকে, "Add to PATH" টিক দাও)।
2. এই ফোল্ডারে `start-windows.bat` double-click করো।
   - প্রথমবার চালালে একটা admin password তৈরি হবে — console-এ দেখাবে আর
     `FIRST-RUN-PASSWORD.txt` ফাইলে থাকবে। Password-টা লিখে রেখে ওই ফাইলটা মুছে দাও।
   - নিজের password চাইলে: `set ADMIN_PASSWORD=তোমার-শক্ত-password` তারপর `python server.py`
3. PC-র IP বের করো: `cmd`-তে `ipconfig` → IPv4 Address (যেমন `192.168.0.105`)।
4. Windows Firewall জিজ্ঞেস করলে Python-কে Private network-এ Allow করো।
5. PC-র browser-এ খোলো: `http://localhost:8766` → admin password দিয়ে লগইন।
6. Zero-setup connect-এর জন্য server চালুর আগে env-এ `AUTOPAIR_KEY` বসাও
   (app build-এর সময় একই key app-এ বসানো থাকে; key কারো সঙ্গে share কোরো না,
   repo-তে তুলো না)। `AUTOPAIR_KEY` না থাকলে auto-connect বন্ধ থাকবে।
7. ফোনের companion app-এ Server URL আগে থেকেই বসানো থাকে — শুধু
   **Start service** চাপলেই app নিজে থেকে connect হয়ে sync শুরু করবে,
   কোনো pairing code লাগবে না।
8. App-এ সব permission দাও, Auto-launch + Allow background activity চালু করো
   (ফোন off/on করলেও app নিজে চালু হবে)। Dashboard-এ তথ্য আসতে শুরু করবে।

PC বন্ধ থাকলে বা অন্য Wi-Fi-তে গেলে ফোন তথ্য পাঠাতে পারবে না — command queue-তে জমে থাকবে।

## VPS / hosting-এ চালানো (যেকোনো জায়গা থেকে দেখতে চাইলে)

- Server-টা তোমার নিজের VPS-এ চালাও: `./start.sh` (বা `PORT=8766 ADMIN_PASSWORD=... python3 server.py`)।
- **সতর্কতা:** SMS, location, notification-এর মতো sensitive তথ্য plain HTTP দিয়ে
  internet-এ পাঠানো নিরাপদ নয়। Internet-এ খুললে অবশ্যই domain + HTTPS reverse proxy
  (যেমন Caddy বা nginx + Let's Encrypt) ব্যবহার করো, আর শক্ত admin password দাও।
  Companion app-এর Server URL তখন হবে `https://তোমার-domain`।
- Firewall-এ শুধু দরকারি port খোলো; HTTPS proxy থাকলে 8766 port বাইরে থেকে বন্ধ রাখো।

## নিরাপত্তা

- Dashboard শুধু admin password দিয়ে খোলে।
- Zero-setup auto-connect শুধু সঠিক `AUTOPAIR_KEY` থাকলেই হয়; ভুল key = 403,
  বারবার চেষ্টা করলে rate-limit। নতুন connect হলে আগের device/token বাতিল হয়ে যায়
  (একটাই ফোনের dashboard)।
- ফোনের token database-এ hash আকারে থাকে, আসলটা থাকে না।
- ফোন হারালে/বিক্রি করলে dashboard থেকে **ফোন unpair করো** — token বাতিল, synced data মুছে যাবে।
- Data থাকে এই ফোল্ডারের `data/`-তে (SQLite + uploaded file)। Backup চাইলে ওই ফোল্ডার কপি করো।

## Port বদলানো

`PORT=9000 python3 server.py` (Windows: `set PORT=9000` তারপর `python server.py`)
