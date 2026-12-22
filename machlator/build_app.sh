#!/usr/bin/env bash
# NxNative.app for Machlator and its disk image: the library window (machlator/app/main.m) with one engine for every game inside, the library that unpacks packages (machlator/unpack) and
# the one that translates a game's code and shaders on the device (machlator/translate: Python, the shader translator and spirv-cross in one process).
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

# The translating library. Python for embedding: python-build-standalone and two wheels, pinned
PY=3.14 PY_VERSION=3.14.11 PY_TAG=20261215 PY_SHA=31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c
curl -fsSL --retry 3 -o "$WORK/python.tar.gz" \
    "https://github.com/astral-sh/python-build-standalone/releases/download/$PY_TAG/cpython-$PY_VERSION%2B$PY_TAG-aarch64-apple-darwin-install_only_stripped.tar.gz"
echo "$PY_SHA  $WORK/python.tar.gz" | shasum -a 256 -c -
tar -xzf "$WORK/python.tar.gz" -C "$WORK"
"$WORK/python/bin/python3" -m pip install --quiet --disable-pip-version-check --only-binary :all: --no-deps --no-compile --target "$WORK/packages" capstone==5.0.9 lz4==4.4.5
TRANSLATE="$APP/Contents/Resources/translate"
"$WORK/python/bin/python3" "$HERE/translate/stage.py" "$TRANSLATE" "$WORK/python" "$WORK/packages"
# Capstone's instructions made in C: its own Python binding took four fifths of the rewriter's time
clang -O2 -Wall -Wextra -Wno-missing-field-initializers -arch arm64 -mmacosx-version-min=13.0 -bundle -undefined dynamic_lookup -I "$WORK/python/include/python$PY" -o "$TRANSLATE/python/packages/nxcs.abi3.so" "$HERE/translate/nxcs.c"
PYTHONPATH="$TRANSLATE/python/packages:$TRANSLATE/src/machlator/translate" "$WORK/python/bin/python3" -B -c 'import nxcapstone as n, capstone as c; assert n.install(); m = c.Cs(c.CS_ARCH_ARM64, c.CS_MODE_ARM); m.detail = True; i = next(m.disasm(bytes.fromhex("20040091"), 0)); assert (i.mnemonic, i.operands[2].imm) == ("add", 1), i'
LIBPY="$TRANSLATE/python/lib/libpython$PY.dylib"
chmod u+w "$LIBPY"
install_name_tool -id "@loader_path/../Resources/translate/python/lib/libpython$PY.dylib" "$LIBPY" 2>/dev/null
F="$APP/Contents/Frameworks"
clang -O2 -Wall -Wextra -arch arm64 -mmacosx-version-min=13.0 -dynamiclib -install_name @rpath/libnxtranslate.dylib -I "$WORK/python/include/python$PY" -o "$F/libnxtranslate.dylib" "$HERE/translate/host.c" "$LIBPY"
SC="$ROOT/dm/third_party/spirv-cross"
clang++ -std=c++17 -O2 -fvisibility=hidden -arch arm64 -mmacosx-version-min=13.0 -dynamiclib -install_name @rpath/libspirv_cross_nx.dylib -I "$SC" -I "$SC/.." -o "$F/libspirv_cross_nx.dylib" \
    "$HERE/translate/lib/spirv_cross_lib.cpp" "$SC"/{spirv_cfg,spirv_cross,spirv_cross_parsed_ir,spirv_glsl,spirv_msl,spirv_parser}.cpp
dotnet publish "$HERE/translate/lib/xlate_lib.csproj" -c Release -r osx-arm64 -nologo -v quiet --artifacts-path "$WORK/artifacts_x" -o "$WORK/xlate" "-p:AesObject=$WORK/aes.o" "-p:NocancelObject=$WORK/nocancel.o" "-p:KernelObject=$WORK/kernel.o"
cp "$WORK/xlate/libdmsh_xlate.dylib" "$F/"
strip -x "$F"/{libnxtranslate,libspirv_cross_nx,libdmsh_xlate}.dylib
if nm -u "$F/libdmsh_xlate.dylib" | grep -E 'CCCrypt|NOCANCEL|_sysctlnametomib$|_task_threads$' | grep -v '_close$NOCANCEL'; then echo "libdmsh_xlate.dylib still asks the system for what Machlator lacks" >&2; exit 1; fi
clang -O2 -Wall -Wextra -arch arm64 -mmacosx-version-min=13.0 -o "$APP/Contents/Resources/engine/nxnative-game" "$HERE/translate/launcher.c"
cp "$WORK/python/lib/python$PY/LICENSE.txt" "$APP/Contents/Resources/licenses/python.txt"
for p in capstone lz4; do
    l="$(find "$WORK/packages" -type f -ipath "*/$p-*.dist-info/*" -iname 'LICEN*' | head -1)"   # a file: newer wheels have a folder licenses
    [[ -n "$l" ]] || { echo "no licence in the package $p" >&2; exit 1; }
    cp "$l" "$APP/Contents/Resources/licenses/python-$p.txt"
done
cp "$ROOT/dm/third_party/ryujinx/LICENSE.txt" "$APP/Contents/Resources/licenses/ryujinx.txt"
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
codesign --force --sign - "$UNPACK" "$F"/{libnxtranslate,libspirv_cross_nx,libdmsh_xlate}.dylib "$APP/Contents/Resources/engine/nxnative-game"
find "$TRANSLATE" \( -name '*.so' -o -name '*.dylib' \) -exec codesign --force --sign - {} +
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
