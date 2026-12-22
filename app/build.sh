#!/usr/bin/env bash
# Manual build (no Gradle/AndroidX): aapt2 -> javac -> d8 -> zipalign -> apksigner
set -euo pipefail
cd "$(dirname "$0")"
SDK="$PWD/toolchain/android-sdk"
BT="$SDK/build-tools/34.0.0"
ANDROID_JAR="$SDK/platforms/android-34/android.jar"
OUT="$PWD/build"
APK="$PWD/PhoneCompanion.apk"
KEYSTORE="$PWD/toolchain/debug.keystore"

if [ ! -f "$ANDROID_JAR" ] || [ ! -x "$BT/aapt2" ]; then
  echo "Android SDK missing, running setup-toolchain.sh..."
  ./setup-toolchain.sh
fi
if [ -x "$PWD/toolchain/jdk/bin/javac" ]; then
  export JAVA_HOME="$PWD/toolchain/jdk"
  export PATH="$JAVA_HOME/bin:$PATH"
fi

rm -rf "$OUT"
mkdir -p "$OUT/res" "$OUT/classes" "$OUT/dex"

echo "== aapt2 compile resources =="
"$BT/aapt2" compile --dir res -o "$OUT/res.zip"

echo "== aapt2 link =="
"$BT/aapt2" link -o "$OUT/app-unsigned.apk" \
  -I "$ANDROID_JAR" \
  --manifest AndroidManifest.xml \
  --java "$OUT" \
  "$OUT/res.zip"

echo "== javac =="
find src -name '*.java' > "$OUT/sources.txt"
# generated R.java (if any) is under $OUT/com/...
find "$OUT" -name 'R.java' >> "$OUT/sources.txt" || true
javac -encoding UTF-8 -source 8 -target 8 -nowarn \
  -bootclasspath "$ANDROID_JAR" \
  -d "$OUT/classes" \
  @"$OUT/sources.txt"

echo "== d8 =="
# jar the classes first (d8 wants dex/jar/class inputs)
(cd "$OUT/classes" && jar cf "$OUT/classes.jar" .)
JAVA_TOOL_OPTIONS="-Xmx768m" "$BT/d8" \
  --lib "$ANDROID_JAR" \
  --min-api 26 \
  --output "$OUT/dex" \
  "$OUT/classes.jar"

echo "== pack classes.dex =="
cp "$OUT/app-unsigned.apk" "$OUT/app-with-dex.apk"
python3 - "$OUT/app-with-dex.apk" "$OUT/dex/classes.dex" <<'PY'
import sys, zipfile
apk, dex = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(apk, 'a', zipfile.ZIP_DEFLATED) as z:
    z.write(dex, 'classes.dex')
print('classes.dex added')
PY

echo "== zipalign =="
"$BT/zipalign" -f -p 4 "$OUT/app-with-dex.apk" "$OUT/app-aligned.apk"

echo "== sign (debug key) =="
if [ ! -f "$KEYSTORE" ]; then
  keytool -genkeypair -keystore "$KEYSTORE" -storepass android -keypass android \
    -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Phone Companion Debug, O=Shariful, C=BD"
fi
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
  --out "$APK" "$OUT/app-aligned.apk"

echo "== verify =="
"$BT/apksigner" verify --verbose "$APK"
"$BT/aapt2" dump badging "$APK" | head -20
ls -lh "$APK"
sha256sum "$APK"
echo "Done: $APK"
