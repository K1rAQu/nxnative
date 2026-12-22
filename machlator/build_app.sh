#!/usr/bin/env bash
# NxNative.app for Machlator and its disk image: the library window (machlator/app/main.m) with one engine for every game inside.
#   machlator/build_app.sh            builds the engine and the app into machlator/dist, and NxNative-Machlator.dmg beside it
# Needs a Mac with the Xcode the project supports (README) and its Metal toolchain, and the .NET SDK 10 (DOTNET_ROOT) for the unpacking library. CCACHE is passed on to the engine's make.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
DIST="$HERE/dist"
APP="$DIST/NxNative.app"
VERSION="${APP_VERSION:-0.1.0}"
BUILD="${BUILD_NUMBER:-1}"

# The engine: every profile of dm/games in one host
DM_GAMES_DIR="$HERE/profile" make -C "$ROOT/dm/host" GAME=machlator CCACHE="${CCACHE:-}" dmhost
CHAIN="$(sed -n 's/^#define DMSH_CHAIN "\([0-9a-f]*\)".*/\1/p' "$ROOT/dm/gfx/nvn/dmsh_chain.h")"
[[ -n "$CHAIN" ]] || { echo "no shader chain in dmsh_chain.h" >&2; exit 1; }

rm -rf "$DIST"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Frameworks" "$APP/Contents/Resources/engine" "$APP/Contents/Resources/licenses"
clang -O2 -Wall -fobjc-arc -arch arm64 -mmacosx-version-min=13.0 -framework Cocoa -o "$APP/Contents/MacOS/NxNative" "$HERE/app/main.m"
# The unpacking library (machlator/unpack): .NET compiled to one native library, with an AES of its own in place of the system's
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
for c in aes nocancel kernel; do clang -O2 -Wall -arch arm64 -mmacosx-version-min=13.0 -c -o "$WORK/$c.o" "$HERE/unpack/$c.c"; done
dotnet publish "$HERE/unpack/nxunpack.csproj" -c Release -r osx-arm64 -nologo -v quiet --artifacts-path "$WORK/artifacts" -o "$WORK/unpack" "-p:AesObject=$WORK/aes.o" "-p:NocancelObject=$WORK/nocancel.o" "-p:KernelObject=$WORK/kernel.o"
UNPACK="$APP/Contents/Frameworks/libnxunpack.dylib"
cp "$WORK/unpack/libnxunpack.dylib" "$UNPACK"
strip -x "$UNPACK"
if nm -u "$UNPACK" | grep -E 'CCCrypt|NOCANCEL|_sysctlnametomib$|_task_threads$' | grep -v '_close$NOCANCEL'; then echo "libnxunpack.dylib still asks the system for what Machlator lacks" >&2; exit 1; fi
cp "$HERE/unpack/LICENSES.txt" "$APP/Contents/Resources/licenses/unpack.txt"
cp "$DOTNET_ROOT/LICENSE.txt" "$APP/Contents/Resources/licenses/dotnet.txt"
cp "$DOTNET_ROOT/ThirdPartyNotices.txt" "$APP/Contents/Resources/licenses/dotnet-notices.txt"
# Not Contents/MacOS/dmhost with a Contents/Resources/dm: that pair is how a packed game is recognised
cp "$ROOT/dm/host/gen/machlator/dmhost" "$APP/Contents/Resources/engine/dmhost"
strip -S "$APP/Contents/Resources/engine/dmhost"
printf '%s\n' "$CHAIN" > "$APP/Contents/Resources/engine/chain.txt"
swift "$ROOT/gui/make_icon.swift" "$APP/Contents/Resources/AppIcon.icns"
cp "$ROOT/LICENSE" "$APP/Contents/Resources/licenses/nxnative.txt"
for lib in libvpx/LICENSE dav1d/COPYING opus/COPYING spirv-cross/LICENSE stb_vorbis/LICENSE lzham/LICENSE vulkan-headers/LICENSE.md; do
    cp "$ROOT/dm/third_party/$lib" "$APP/Contents/Resources/licenses/$(dirname "$lib").txt"
done

cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleDisplayName</key>
	<string>NxNative</string>
	<key>CFBundleExecutable</key>
	<string>NxNative</string>
	<key>CFBundleIconFile</key>
	<string>AppIcon</string>
	<key>CFBundleIdentifier</key>
	<string>org.nxnative.machlator</string>
	<key>CFBundleInfoDictionaryVersion</key>
	<string>6.0</string>
	<key>CFBundleName</key>
	<string>NxNative</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>CFBundleShortVersionString</key>
	<string>$VERSION</string>
	<key>CFBundleVersion</key>
	<string>$BUILD</string>
	<key>LSApplicationCategoryType</key>
	<string>public.app-category.utilities</string>
	<key>LSMinimumSystemVersion</key>
	<string>13.0</string>
	<key>NSHighResolutionCapable</key>
	<true/>
</dict>
</plist>
EOF
plutil -lint "$APP/Contents/Info.plist"
codesign --force --sign - "$APP/Contents/Resources/engine/dmhost"
codesign --force --sign - "$UNPACK"
codesign --force --sign - "$APP"
codesign --verify --strict "$APP"
"$APP/Contents/MacOS/NxNative" --check-library

# HFS+ and zlib: what Machlator's installer has read the longest
mkdir "$DIST/image"
cp -R "$APP" "$DIST/image/"
hdiutil create -quiet -ov -fs HFS+ -format UDZO -volname NxNative -srcfolder "$DIST/image" "$DIST/NxNative-Machlator.dmg"
hdiutil verify -quiet "$DIST/NxNative-Machlator.dmg"
echo "engine: shader chain $CHAIN"
ls -l "$DIST/NxNative-Machlator.dmg" "$UNPACK" "$APP/Contents/MacOS/NxNative" "$APP/Contents/Resources/engine/dmhost"
