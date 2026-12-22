# Phone Companion Server — নিজের ফোনের সব তথ্য নিজের website-এ

এটা তোমার নিজের Realme C75 ফোনের জন্য backend + dashboard website।
ফোনের companion app তথ্য পাঠাবে এই server-এ, আর তুমি browser-এ dashboard খুলে
battery, notification, SMS, call, contacts, calendar, file/ছবি, location,
live screen — সব দেখতে পারবে। কোনো demo/বানানো তথ্য নেই; ফোন pair না করা পর্যন্ত সব ফাঁকা থাকবে।

শুধু Python 3 লাগবে, কোনো pip install লাগবে না।

## Windows PC-তে চালানো (সবচেয়ে সহজ, একই Wi-Fi)

1. PC-তে Python 3 install করো (python.org থেকে, "Add to PATH" টিক দাও)।
2. এই ফোল্ডারে `start-windows.bat` double-click করো।
   - প্রথমবার চালালে একটা admin password তৈরি হবে — console-এ দেখাবে আর
     `FIRST-RUN-PASSWORD.txt` ফাইলে থাকবে। Password-টা লিখে রেখে ওই ফাইলটা মুছে দাও।
   - নিজের password চাইলে: `set ADMIN_PASSWORD=তোমার-শক্ত-password` তারপর `python server.py`
3. PC-র IP বের করো: `cmd`-তে `ipconfig` → IPv4 Address (যেমন `192.168.0.105`)।
4. Windows Firewall জিজ্ঞেস করলে Python-কে Private network-এ Allow করো।
5. PC-র browser-এ খোলো: `http://localhost:8766` → admin password দিয়ে লগইন।
6. Dashboard-এর "সেটআপ ও Pairing" অংশে **Pairing code বানাও** চাপো (৬-সংখ্যার code, ১০ মিনিট valid)।
7. ফোনের companion app-এ Server URL দাও: `http://192.168.0.105:8766`
   (তোমার PC-র আসল IP বসাও), তারপর pairing code-টা দাও। ফোন আর PC একই Wi-Fi-তে থাকতে হবে।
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

- Dashboard শুধু admin password দিয়ে খোলে; pairing code একবারই ব্যবহার হয়, ১০ মিনিটে মেয়াদ শেষ।
- ফোনের token আর pairing code database-এ hash আকারে থাকে, আসলটা থাকে না।
- ফোন হারালে/বিক্রি করলে dashboard থেকে **ফোন unpair করো** — token বাতিল, synced data মুছে যাবে।
- Live screen প্রতিবার ফোনে consent popup approve করতে হয় (Android-এর নিয়ম)।
- Data থাকে এই ফোল্ডারের `data/`-তে (SQLite + uploaded file)। Backup চাইলে ওই ফোল্ডার কপি করো।

## Port বদলানো

`PORT=9000 python3 server.py` (Windows: `set PORT=9000` তারপর `python server.py`)
