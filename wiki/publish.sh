#!/bin/sh
# Copy these pages to the GitHub wiki. The wiki must be turned on, and its first
# page saved once in the browser, before GitHub accepts a push.
set -eu
cd "$(dirname "$0")"
repo=magikh0e/ha-kiai
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
git clone -q "https://github.com/$repo.wiki.git" "$out"
for page in *.md; do
    # Wiki links have no .md, and pictures are copied into the wiki.
    sed -E -e "s#\]\(([A-Za-z-]+)\.md\)#](\1)#g" \
        -e "s#\.\./docs/images/#images/#g" \
        "$page" >"$out/$page"
done
mkdir -p "$out/images"
for picture in $(sed -nE 's#.*\(\.\./docs/images/([^)]+)\).*#\1#p' *.md | sort -u); do
    cp "../docs/images/$picture" "$out/images/"
done
cd "$out"
git add -A
git diff --cached --quiet && { echo "Nothing to publish"; exit 0; }
git commit -qm "Update from the wiki folder"
git push -q
echo "Published"
