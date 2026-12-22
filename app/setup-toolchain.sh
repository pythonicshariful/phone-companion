#!/usr/bin/env bash
# Downloads Temurin JDK 17 + Android SDK cmdline tools, platform android-34
# and build-tools 34.0.0 into ./toolchain (gitignored, no root needed).
set -euo pipefail
cd "$(dirname "$0")"
SDK="$PWD/toolchain/android-sdk"
JDK_DIR="$PWD/toolchain/jdk"
mkdir -p toolchain

if [ ! -x "$JDK_DIR/bin/javac" ]; then
  if command -v javac >/dev/null 2>&1; then
    echo "Using system javac: $(command -v javac)"
  else
    echo "Downloading Temurin JDK 17..."
    curl -fL -o toolchain/jdk17.tar.gz \
      "https://api.adoptium.net/v3/binary/latest/17/ga/linux/x64/jdk/hotspot/normal/eclipse"
    rm -rf toolchain/jdk-tmp "$JDK_DIR"
    mkdir -p toolchain/jdk-tmp
    tar -xzf toolchain/jdk17.tar.gz -C toolchain/jdk-tmp --strip-components=1
    mv toolchain/jdk-tmp "$JDK_DIR"
    rm -f toolchain/jdk17.tar.gz
  fi
fi
if [ -x "$JDK_DIR/bin/java" ]; then
  export JAVA_HOME="$JDK_DIR"
  export PATH="$JDK_DIR/bin:$PATH"
fi
java -version

if [ ! -x "$SDK/cmdline-tools/latest/bin/sdkmanager" ]; then
  echo "Downloading Android command-line tools..."
  curl -fL -o toolchain/cmdline-tools.zip \
    https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip
  rm -rf toolchain/cmdline-tools-tmp
  mkdir -p toolchain/cmdline-tools-tmp "$SDK/cmdline-tools"
  unzip -q toolchain/cmdline-tools.zip -d toolchain/cmdline-tools-tmp
  mv toolchain/cmdline-tools-tmp/cmdline-tools "$SDK/cmdline-tools/latest"
  rm -rf toolchain/cmdline-tools-tmp toolchain/cmdline-tools.zip
fi

export ANDROID_SDK_ROOT="$SDK"
export ANDROID_HOME="$SDK"
if [ ! -f "$SDK/platforms/android-34/android.jar" ] || [ ! -x "$SDK/build-tools/34.0.0/aapt2" ]; then
  SDKM="$SDK/cmdline-tools/latest/bin/sdkmanager"
  yes | "$SDKM" --sdk_root="$SDK" --licenses >/dev/null 2>&1 || true
  "$SDKM" --sdk_root="$SDK" "platforms;android-34" "build-tools;34.0.0" || true
fi
# Fallback: direct zip download (works behind proxies where sdkmanager fails)
if [ ! -f "$SDK/platforms/android-34/android.jar" ]; then
  echo "Downloading platform android-34 zip..."
  curl -fL -o toolchain/platform-34.zip \
    https://dl.google.com/android/repository/platform-34-ext7_r03.zip
  rm -rf toolchain/platform-tmp
  mkdir -p toolchain/platform-tmp "$SDK/platforms"
  unzip -q toolchain/platform-34.zip -d toolchain/platform-tmp
  # zip contains a single top folder (android-34 or similar)
  TOP="$(find toolchain/platform-tmp -maxdepth 2 -name android.jar | head -1 | xargs -r dirname)"
  rm -rf "$SDK/platforms/android-34"
  mv "$TOP" "$SDK/platforms/android-34"
  rm -rf toolchain/platform-tmp toolchain/platform-34.zip
fi
if [ ! -x "$SDK/build-tools/34.0.0/aapt2" ]; then
  echo "Downloading build-tools 34.0.0 zip..."
  curl -fL -o toolchain/build-tools.zip \
    https://dl.google.com/android/repository/build-tools_r34-linux.zip
  rm -rf toolchain/bt-tmp
  mkdir -p toolchain/bt-tmp "$SDK/build-tools"
  unzip -q toolchain/build-tools.zip -d toolchain/bt-tmp
  TOP="$(find toolchain/bt-tmp -maxdepth 2 -name aapt2 | head -1 | xargs -r dirname)"
  rm -rf "$SDK/build-tools/34.0.0"
  mv "$TOP" "$SDK/build-tools/34.0.0"
  chmod +x "$SDK/build-tools/34.0.0/"* || true
  rm -rf toolchain/bt-tmp toolchain/build-tools.zip
fi
echo "Toolchain ready: $SDK"
