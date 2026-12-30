#!/bin/bash
# Julkaisee lisäosan 1.180.0 vain klo 8-22 ja vain, kun pääkoodari on antanut luvan.
# Lupa = haara claude/lupa-1800-<zipin sha256>, jonka kärki on mainin kärki. Odottaa enintään 48 h.
export PATH="/opt/homebrew/bin:$PATH"
JUURI=/Users/nikokuikka/klevra-home-julkaisu
U=https://github.com/nikokuikka-sys/klevra-homeassistant.git
REPO=nikokuikka-sys/klevra-homeassistant
N=1800; V=1.180.0
H=556056fa415cea56a4949c7d7f9ef024a6290add08c070ac1f73bf36c85cab79
LOPPU=$(( $(date +%s) + 172800 ))
while [ "$(date +%s)" -lt "$LOPPU" ]; do
  sleep 45
  T=$(TZ=Europe/Helsinki date +%-H)
  [ "$T" -ge 8 ] && [ "$T" -lt 22 ] || continue
  C=$(git ls-remote "$U" "refs/heads/claude/lupa-$N-$H" | cut -f1)
  [ -n "$C" ] || continue
  M=$(git ls-remote "$U" refs/heads/main | cut -f1)
  [ "$C" = "$M" ] || { echo "$V: lupa ei ole mainin kärki"; continue; }
  D="$JUURI/.koe/jl$N"
  [ -d "$D" ] || git clone -q --depth 1 -b "claude/julkaisu-$N" "$U" "$D" || continue
  cd "$D" || exit 1
  echo "$H  klevra-$V.zip" | shasum -a 256 -c - || exit 1
  gh release create "v$V" "klevra-$V.zip" "klevra-$V.zip.sha256" --repo "$REPO" --target "$C" --title "Klevra Home $V" --notes-file kuvaus.md
  K=$?
  echo "$V julkaisun paluukoodi $K klo $(TZ=Europe/Helsinki date +%H.%M)"
  exit $K
done
echo "$V: lupaa ei tullut 48 tunnissa"
