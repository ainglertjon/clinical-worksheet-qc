#!/usr/bin/env bash
# Fetch the OCR files web/index.html serves from its own folder (they are too large to keep in git).
# tesseract.js 6.0.1 (Apache-2.0), tesseract.js-core 6.0.0, English LSTM model 4.0.0_best_int.
# The model is stored as base64 text because the artifact host serves no .traineddata files.
set -euo pipefail
cd "$(dirname "$0")/../web"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
(cd "$tmp" && npm pack -s tesseract.js@6.0.1 tesseract.js-core@6.0.0 @tesseract.js-data/eng@1.0.0 >/dev/null)
mkdir -p ocr "$tmp/x"
for f in "$tmp"/*.tgz; do d="$tmp/x/$(basename "$f" .tgz)"; mkdir -p "$d"; tar xzf "$f" -C "$d"; done
cp "$tmp"/x/tesseract.js-6.0.1/package/dist/{tesseract.min.js,worker.min.js} ocr/
cp "$tmp"/x/tesseract.js-core-6.0.0/package/{tesseract-core-lstm.wasm.js,tesseract-core-simd-lstm.wasm.js} ocr/
base64 -w0 "$tmp"/x/tesseract.js-data-eng-1.0.0/package/4.0.0_best_int/eng.traineddata.gz > ocr/eng-traineddata-gz.b64.txt
echo "OCR files written to web/ocr/"
