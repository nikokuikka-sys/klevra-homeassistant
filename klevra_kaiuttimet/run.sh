#!/usr/bin/with-contenv bashio
# Asetukset luetaan Pythonissa tiedostosta /data/options.json, joten avain ei näy prosessilistassa eikä lokissa.
bashio::log.info "Klevra Kaiuttimet käynnistyy."
cd /opt/klevra || exit 1
exec python3 -m kaiuttimet
