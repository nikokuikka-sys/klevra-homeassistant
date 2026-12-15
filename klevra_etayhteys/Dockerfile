# 🔴 ARG ENNEN ENSIMMÄISTÄ FROM-RIVIÄ. [Rukotie 15.12.2026: «An unknown error occurred while trying to build the image»]
# Monivaiheisessa rakennuksessa FROM-rivien välissä esitelty ARG kuuluu vain edelliseen vaiheeseen: `FROM ${BUILD_FROM}`
# sai tyhjän arvon ja rakennus kaatui aina. Supervisor antaa BUILD_FROM-arvon build.yaml:sta.
ARG BUILD_FROM

# Cloudflaren virallinen cloudflared-image, versio ja tiiviste kiinnitetty (monialustainen indeksi).
# Binääri kopioidaan sellaisenaan Home Assistantin perusimageen, jossa on bashio asetusten lukuun.
FROM cloudflare/cloudflared:2026.11.2@sha256:55c7e3e8d89d5e8d20b75a82f3602cbf98e06db406e73e282073cfdc5a9a3af6 AS cloudflared

FROM ${BUILD_FROM}
COPY --from=cloudflared /usr/local/bin/cloudflared /usr/bin/cloudflared
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD [ "/run.sh" ]
