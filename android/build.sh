#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
sdk="${ANDROID_SDK_ROOT:-${ANDROID_HOME:?Set ANDROID_HOME or ANDROID_SDK_ROOT}}"
tools="$sdk/build-tools/35.0.0"
platform="$sdk/platforms/android-35/android.jar"
rm -rf build
mkdir -p build/java build/dex build/out
"$tools/aapt2" compile --dir res -o build/resources.zip
"$tools/aapt2" link -I "$platform" --manifest AndroidManifest.xml -o build/resources.apk build/resources.zip
javac --release 8 -classpath "$platform" -d build/java $(find src -name '*.java')
"$tools/d8" --min-api 26 --lib "$platform" --output build/dex $(find build/java -name '*.class')
cp build/resources.apk build/unaligned.apk
(cd build/dex && zip -q -0 ../unaligned.apk classes.dex)
"$tools/zipalign" -p -f 4 build/unaligned.apk build/out/GamesPlanet_PS2_USB_unsigned.apk
