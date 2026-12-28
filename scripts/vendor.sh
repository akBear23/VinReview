#!/bin/sh
# Rebuild web/static/vendor from npm. Usage: scripts/vendor.sh EMPTY_SCRATCH_DIR
set -eu
PDFJS=6.5.438 KATEX=0.19.4 NOTO=6.0.1
vendor="$(cd "$(dirname "$0")/.." && pwd)/web/static/vendor"
cd "$1"
npm pack --silent "pdfjs-dist@$PDFJS" "katex@$KATEX" "@fontsource/noto-sans@$NOTO"
for name in pdfjs-dist katex fontsource-noto-sans; do
    mkdir "$name"
    tar xzf "$name"-*.tgz -C "$name" --strip-components=1
done
rm -rf "$vendor"
mkdir -p "$vendor/pdfjs/wasm" "$vendor/katex/fonts" "$vendor/noto-sans"

# No sandbox or quickjs files: PDF scripting stays off.
cp pdfjs-dist/LICENSE pdfjs-dist/build/pdf.min.mjs pdfjs-dist/build/pdf.worker.min.mjs \
    pdfjs-dist/web/pdf_viewer.mjs pdfjs-dist/web/pdf_viewer.css "$vendor/pdfjs/"
cp -r pdfjs-dist/cmaps pdfjs-dist/standard_fonts pdfjs-dist/iccs pdfjs-dist/web/images "$vendor/pdfjs/"
for file in pdfjs-dist/wasm/*; do
    case "$file" in *quickjs* | *QUICKJS*) ;; *) cp "$file" "$vendor/pdfjs/wasm/" ;; esac
done

cp katex/LICENSE katex/dist/katex.min.css katex/dist/katex.min.js "$vendor/katex/"
cp katex/dist/fonts/*.woff2 "$vendor/katex/fonts/"

cp fontsource-noto-sans/LICENSE "$vendor/noto-sans/"
for weight in 400 400-italic 600 700; do
    for subset in vietnamese latin-ext latin; do
        cat "fontsource-noto-sans/$subset-$weight.css"
    done
done | sed 's#\./files/##g; s#, url([^)]*\.woff) format([^)]*)##g' > "$vendor/noto-sans/noto-sans.css"
grep -o '[a-z0-9-]*\.woff2' "$vendor/noto-sans/noto-sans.css" | sort -u | while read -r file; do
    cp "fontsource-noto-sans/files/$file" "$vendor/noto-sans/"
done
printf 'pdfjs-dist %s (Apache-2.0)\nkatex %s (MIT)\n@fontsource/noto-sans %s (OFL-1.1)\nRebuild with scripts/vendor.sh.\n' \
    "$PDFJS" "$KATEX" "$NOTO" > "$vendor/VERSIONS.txt"
