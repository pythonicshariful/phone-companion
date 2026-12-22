# Phone Companion

নিজের Android ফোনের (Realme C75) তথ্য নিজের website থেকে দেখার ব্যবস্থা — দুই অংশ:

- `app/` — ফোনের companion app-এর source code (Android, Java)। ফোনে install করে সব permission দিলে battery, notification, ছবি/file, SMS, call log, contacts, calendar, location website-এ পাঠায়। Reboot-এর পর auto-run হয়। Live screen-এর জন্য প্রতিবার ফোনে consent লাগে।
- `server/` — website/server-এর source code (Python 3, কোনো pip install লাগে না)। PC বা VPS-এ চালিয়ে password দিয়ে login করে ফোনের সব তথ্য দেখা যায়, ring/lock/screenshot command পাঠানো যায়।

## নিরাপত্তা

- এই repo public হলেও তোমার ফোনের কোনো তথ্য এখানে নেই — তথ্য থাকে শুধু তোমার server-এ, password login-এর পেছনে।
- Keystore, password, token কখনো repo-তে তুলো না (`.gitignore`-এ বাদ দেওয়া আছে)।
- Server internet-এ চালালে অবশ্যই HTTPS + শক্ত admin password ব্যবহার করো। Plain HTTP শুধু একই Wi-Fi/LAN-এর জন্য।

চালানোর ধাপ: `server/README-BN.md` দেখো।
