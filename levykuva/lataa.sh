#!/usr/bin/env bash
# Lataa kiinnitetyn tiedoston ja tarkistaa SHA256:n. Väärä tiiviste → poistetaan ja virhe.
# Käyttö: levykuva/lataa.sh <url> <kohde> <sha256>
set -euo pipefail
URL=$1 KOHDE=$2 ODOTETTU=$3
curl -fsSL --retry 4 --retry-delay 5 -o "$KOHDE" "$URL"
SAATU=$(sha256sum "$KOHDE" | cut -d' ' -f1)
if [ "$SAATU" != "$ODOTETTU" ]; then
  rm -f "$KOHDE"
  echo "VIRHE: SHA256 ei täsmää: $URL" >&2
  echo "  odotettu $ODOTETTU" >&2
  echo "  saatu    $SAATU" >&2
  exit 1
fi
echo "OK $(basename "$KOHDE") $SAATU"
