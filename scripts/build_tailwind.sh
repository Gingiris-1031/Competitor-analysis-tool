#!/bin/sh
# Rebuild static/css/tailwind.css after changing Tailwind classes in static pages or JS.
# Uses the standalone Tailwind CLI v3.4.17 (github.com/tailwindlabs/tailwindcss/releases), path in $TAILWIND_BIN.
set -e
cd "$(dirname "$0")/.."
"${TAILWIND_BIN:-tailwindcss}" -c tailwind.config.js -i styles/tailwind.input.css -o static/css/tailwind.css --minify
