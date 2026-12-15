#!/usr/bin/with-contenv bashio
# 🌐 Token tulee ympäristömuuttujana, ei komentoriville (ei näy prosessilistassa eikä lokissa).
TUNNEL_TOKEN="$(bashio::config 'tunnel_token')"
if bashio::var.is_empty "${TUNNEL_TOKEN}"; then
  bashio::log.warning "Etäyhteyttä ei ole otettu käyttöön. Ota se käyttöön Klevra Home -sovelluksesta."
  exec sleep infinity
fi
export TUNNEL_TOKEN
bashio::log.info "Etäyhteys käynnistyy (cloudflared $(cloudflared --version 2>/dev/null | awk '{print $3}'))."
exec cloudflared tunnel --no-autoupdate --loglevel warn run
