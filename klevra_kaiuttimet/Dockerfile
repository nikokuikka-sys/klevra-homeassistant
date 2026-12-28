# Monialustainen perusimage (aarch64, amd64). build.yaml on Supervisorissa vanhentunut, joten pohja on suoraan tässä.
FROM ghcr.io/home-assistant/base-python:3.13-alpine3.23

# libpulse = asiakaskirjasto Home Assistantin PulseAudioon. BlueZ tai PulseAudio-palvelinta ei asenneta: ne ovat isännässä.
# Valmiit kuulutukset luetaan libsndfilella, joka tulee libpulsen mukana (kaiuttimet/purku.py). Älä lisää sitä tähän: puuttuva paketti kaataisi rakentamisen.
# Kodin kellonaika (yöllä tavalliset kuulutukset ovat hiljaisempia) tulee pohjakuvan omasta tzdata-paketista ja Supervisorin TZ-muuttujasta.
RUN apk add --no-cache libpulse

COPY requirements.txt /tmp/requirements.txt
# Vain valmiit paketit: Raspberryssä ei käännetä mitään.
RUN pip3 install --no-cache-dir --no-deps --only-binary :all: -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY kaiuttimet /opt/klevra/kaiuttimet
COPY aanet /opt/klevra/aanet
# Vain varoitus rakennuslokiin, ei virhettä: ilman Ogg-tukea lisäosa toimii ja kuulutukset puhutaan.
RUN cd /opt/klevra && python3 -B -c "import sys; from kaiuttimet import purku; sys.exit(not purku.toimii())" || echo "VAROITUS: valmiita kuulutuksia ei voi lukea tässä kuvassa (libsndfile). Kuulutukset puhutaan."
COPY KOLMANNET-OSAPUOLET.md /opt/klevra/
COPY run.sh /run.sh
RUN chmod a+x /run.sh
CMD [ "/run.sh" ]
