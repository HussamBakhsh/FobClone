#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
SDK_ROOT="${ANDROID_SDK_ROOT:-$HOME/android-sdk}"
JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home}"
BUILD_TOOLS="${ANDROID_BUILD_TOOLS:-$SDK_ROOT/build-tools/35.0.0}"
PLATFORM_JAR="${ANDROID_PLATFORM_JAR:-$SDK_ROOT/platforms/android-35/android.jar}"
SRC="$ROOT/app/src/main"
BUILD="$ROOT/build"
KEYSTORE="$ROOT/debug.keystore"

export JAVA_HOME
export PATH="$JAVA_HOME/bin:$BUILD_TOOLS:$PATH"

rm -rf "$BUILD"
mkdir -p "$BUILD/gen" "$BUILD/classes" "$BUILD/dex"

aapt package -f -m -J "$BUILD/gen" -M "$SRC/AndroidManifest.xml" -S "$SRC/res" -I "$PLATFORM_JAR"
javac -source 1.8 -target 1.8 -bootclasspath "$PLATFORM_JAR" -d "$BUILD/classes" $(find "$BUILD/gen" "$SRC/java" -name '*.java')
d8 --lib "$PLATFORM_JAR" --output "$BUILD/dex" $(find "$BUILD/classes" -name '*.class')
aapt package -f --min-sdk-version 23 --target-sdk-version 35 -M "$SRC/AndroidManifest.xml" -S "$SRC/res" -I "$PLATFORM_JAR" -F "$BUILD/FobCloneKiosk-unsigned.apk"
(cd "$BUILD/dex" && zip -q -u "$BUILD/FobCloneKiosk-unsigned.apk" classes.dex)
zipalign -f 4 "$BUILD/FobCloneKiosk-unsigned.apk" "$BUILD/FobCloneKiosk-aligned.apk"

if [ ! -f "$KEYSTORE" ]; then
    keytool -genkeypair -v \
        -keystore "$KEYSTORE" \
        -storepass android \
        -alias fobclone \
        -keypass android \
        -keyalg RSA \
        -keysize 2048 \
        -validity 10000 \
        -dname 'CN=FobClone Kiosk,O=FobClone,C=US'
fi

apksigner sign \
    --ks "$KEYSTORE" \
    --ks-pass pass:android \
    --key-pass pass:android \
    --out "$BUILD/FobCloneKiosk.apk" \
    "$BUILD/FobCloneKiosk-aligned.apk"

apksigner verify --verbose "$BUILD/FobCloneKiosk.apk"
echo "$BUILD/FobCloneKiosk.apk"
