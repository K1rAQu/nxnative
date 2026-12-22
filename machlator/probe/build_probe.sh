#!/usr/bin/env bash
# NxProbe.app and its disk image (machlator/probe/dist): Python, the shader translator and spirv-cross as libraries in one process, see main.m.
# Needs an arm64 Mac with Xcode's command line tools and the .NET SDK 10. It holds no game's files.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
DIST="$HERE/dist"
APP="$DIST/NxProbe.app"
RES="$APP/Contents/Resources"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
VERSION="${APP_VERSION:-0.1.0}"
BUILD="${BUILD_NUMBER:-1}"
export MACOSX_DEPLOYMENT_TARGET=13.0

# Python for embedding: python-build-standalone, pinned by digest (3.14 has zstd of its own, which a NUP needs)
PY_TAG=20261215 PY_VERSION=3.14.11 PY=3.14
PY_SHA=31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c

rm -rf "$DIST"
mkdir -p "$APP/Contents/MacOS" "$RES/lib" "$RES/shaders" "$RES/licenses"
curl -fsSL --retry 3 -o "$WORK/python.tar.gz" \
    "https://github.com/astral-sh/python-build-standalone/releases/download/$PY_TAG/cpython-$PY_VERSION%2B$PY_TAG-aarch64-apple-darwin-install_only_stripped.tar.gz"
echo "$PY_SHA  $WORK/python.tar.gz" | shasum -a 256 -c -
tar -xzf "$WORK/python.tar.gz" -C "$RES"
"$RES/python/bin/python3" -m pip install --quiet --disable-pip-version-check --only-binary :all: --no-deps --no-compile capstone==5.0.9 lz4==4.4.5
cp "$RES/python/lib/python$PY/LICENSE.txt" "$RES/licenses/python.txt"

XLATE_SHA="$(python3 "$ROOT/dm/gfx/tools/dmsh_chain.py" --xlate-source-sha)"
dotnet publish "$HERE/xlate_lib/xlate_lib.csproj" -c Release -r osx-arm64 -nologo -v quiet --artifacts-path "$WORK/artifacts" -o "$WORK/xlate" "-p:XlateSourceSha=$XLATE_SHA"
cp "$WORK/xlate/libdmsh_xlate.dylib" "$RES/lib/"
strip -x "$RES/lib/libdmsh_xlate.dylib"

SC="$ROOT/dm/third_party/spirv-cross"
clang++ -std=c++17 -O2 -arch arm64 -fvisibility=hidden -w -dynamiclib -install_name @rpath/libspirv_cross_nx.dylib -I "$SC" -o "$RES/lib/libspirv_cross_nx.dylib" \
    "$HERE/spirv_cross_lib.cpp" "$SC"/spirv_msl.cpp "$SC"/spirv_glsl.cpp "$SC"/spirv_cross.cpp "$SC"/spirv_parser.cpp "$SC"/spirv_cross_parsed_ir.cpp "$SC"/spirv_cfg.cpp

# What the chain's own programs make of the shaders: the app compares with it
python3 "$HERE/make_shaders.py" "$RES/shaders" "$ROOT/dm/gfx/tools/dmsh_xlate_bin/dmsh_xlate" "$ROOT/dm/gfx/tools/spirv_cross_bin/spirv-cross"
printf '{"xlate_source": "%s"}\n' "$XLATE_SHA" > "$RES/shaders/build.json"
cp "$HERE/probe.py" "$RES/"

clang -O2 -Wall -fobjc-arc -arch arm64 -framework Cocoa -I "$RES/python/include/python$PY" -o "$APP/Contents/MacOS/NxProbe" "$HERE/main.m"
# Only what an embedded Python reads: no programs, headers, tests or window toolkit
rm -rf "$RES/python/bin" "$RES/python/include" "$RES/python/share" "$RES/python/lib/pkgconfig" "$RES/python/lib/python$PY"/{idlelib,tkinter,turtledemo,ensurepip,test} \
    "$RES/python/lib/python$PY"/config-* "$RES/python/lib/python$PY/site-packages"/pip* "$RES/python/lib"/{tcl,tk,itcl,thread}* "$RES/python/lib"/libt{cl,k}*
find "$RES/python" -name __pycache__ -type d -prune -exec rm -rf {} +
cp "$ROOT/LICENSE" "$RES/licenses/nxnative.txt"
cp "$SC/LICENSE" "$RES/licenses/spirv-cross.txt"
find "$ROOT/dm/third_party/ryujinx" -maxdepth 1 -iname 'LICENSE*' -exec cp {} "$RES/licenses/ryujinx.txt" \;

cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleDisplayName</key>
	<string>NxProbe</string>
	<key>CFBundleExecutable</key>
	<string>NxProbe</string>
	<key>CFBundleIdentifier</key>
	<string>org.nxnative.machlator.probe</string>
	<key>CFBundleInfoDictionaryVersion</key>
	<string>6.0</string>
	<key>CFBundleName</key>
	<string>NxProbe</string>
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
find "$RES" \( -name '*.dylib' -o -name '*.so' \) -type f -exec codesign --force --sign - {} \;
codesign --force --sign - "$APP"

# The whole test on the Mac first: a step that fails here says nothing about Machlator
"$APP/Contents/MacOS/NxProbe" --console
codesign --verify --strict "$APP"   # the run wrote nothing into the app

mkdir "$DIST/image"
cp -R "$APP" "$DIST/image/"
hdiutil create -quiet -ov -fs HFS+ -format UDZO -volname NxProbe -srcfolder "$DIST/image" "$DIST/NxProbe.dmg"
hdiutil verify -quiet "$DIST/NxProbe.dmg"
du -sh "$APP" "$RES/python" "$RES/lib"
ls -l "$DIST/NxProbe.dmg"
