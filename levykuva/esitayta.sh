#!/usr/bin/env bash
# Klevra Home Pi — esitäyttää purettuun HAOS-levykuvaan (.img) Home Assistantin
# custom_components-hakemiston: klevra-integraatio.
# HACSia ei esitäytetä: HA 2026.11:stä alkaen se on sisäänrakennettu
# Marketplace-integraationa, eikä HA lataa custom_components/hacs-hakemistoa.
#
# Käyttö: sudo levykuva/esitayta.sh <kuva.img> <klevra-hakemisto>
#
# Miten tämä toimii (selvitys: levykuva/TILANNE.md):
#  - HAOS-kuvan viimeinen osio on data (GPT-nimi hassos-data, ext4). Se on kuvassa
#    valmiina mutta kutistettu minimiin (~20 Mt vapaata). Varaa jätetään tulevillekin
#    lisäyksille, joten kuvaa kasvatetaan aina.
#  - Siksi kuvaa kasvatetaan KASVU-verran, data-osio venytetään loppuun asti
#    (sama sfdisk-temppu kuin HAOS:n oma haos-expand ensimmäisellä käynnistyksellä)
#    ja tiedostojärjestelmä kasvatetaan resize2fs:llä.
#  - Kortilla haos-expand venyttää osion myöhemmin koko kortin kokoiseksi.
#  - Raspberry Pi 4:n hybridi-MBR säilyy: sfdisk kirjoittaa silloin vain GPT:n.
#  - Home Assistantin asetushakemisto on data-osiolla polussa
#    supervisor/homeassistant (laitteella /mnt/data/supervisor/homeassistant).
#    Kun HA käynnistyy ensimmäisen kerran, se luo puuttuvan configuration.yaml:n
#    itse ja löytää custom_components-hakemiston valmiina.
set -euo pipefail

KUVA=${1:?kuva.img puuttuu}
KLEVRA=${2:?klevra-hakemisto puuttuu}
KASVU=${KASVU:-192M}

[ -f "$KLEVRA/manifest.json" ] || { echo "VIRHE: $KLEVRA/manifest.json puuttuu" >&2; exit 1; }

echo "== Kasvatetaan kuvaa $KASVU"
truncate -s "+$KASVU" "$KUVA"
# GPT:n varaotsake kuvan loppuun, muuten sfdisk ei näe uutta tilaa.
sfdisk -q --relocate gpt-bak-std "$KUVA"

# Data-osio etsitään GPT-nimellä, ei numerolla.
read -r NRO <<<"$(sfdisk -J "$KUVA" | python3 -I -c '
import json,sys
t=json.load(sys.stdin)["partitiontable"]
osiot=t["partitions"]
for i,o in enumerate(osiot,1):
    if o.get("name")=="hassos-data":
        assert i==len(osiot), "hassos-data ei ole viimeinen osio"
        print(o["node"][len(t["device"]):])
        break
else:
    sys.exit("hassos-data-osiota ei löytynyt")
')"
echo "== Venytetään osio $NRO (hassos-data) kuvan loppuun"
echo ", +" | sfdisk -q --no-reread --no-tell-kernel -N "$NRO" "$KUVA"
sfdisk -V "$KUVA"

read -r ALKU KOKO <<<"$(sfdisk -J "$KUVA" | python3 -I -c '
import json,sys
o=[p for p in json.load(sys.stdin)["partitiontable"]["partitions"] if p.get("name")=="hassos-data"][0]
print(o["start"]*512, o["size"]*512)')"

LOOP=$(losetup -f --show --offset "$ALKU" --sizelimit "$KOKO" "$KUVA")
MNT=$(mktemp -d)
siivous() { umount "$MNT" 2>/dev/null || true; losetup -d "$LOOP" 2>/dev/null || true; rmdir "$MNT" 2>/dev/null || true; }
trap siivous EXIT

[ "$(blkid -o value -s LABEL "$LOOP")" = "hassos-data" ] || { echo "VIRHE: osion nimiö ei ole hassos-data" >&2; exit 1; }
e2fsck -fy "$LOOP" >/dev/null
resize2fs "$LOOP" >/dev/null
mount "$LOOP" "$MNT"

[ -f "$MNT/supervisor/updater.json" ] || { echo "VIRHE: ei näytä HAOS:n data-osiolta" >&2; exit 1; }

KOHDE="$MNT/supervisor/homeassistant/custom_components"
mkdir -p "$KOHDE"
rm -rf "$KOHDE/klevra"
cp -a "$KLEVRA" "$KOHDE/klevra"
# Ei Python-välimuisteja eikä testejä kuvaan.
find "$KOHDE" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R 0:0 "$MNT/supervisor/homeassistant"
chmod 755 "$MNT/supervisor/homeassistant" "$KOHDE"

echo "== Esitäytetty:"
for d in klevra; do
  python3 -I -c 'import json,sys;m=json.load(open(sys.argv[1]));print(" ",m["domain"],m["version"])' "$KOHDE/$d/manifest.json"
done
df -h "$MNT" | tail -1

umount "$MNT"
e2fsck -fn "$LOOP" >/dev/null
echo "== Valmis: $KUVA"
