"""Tehon, energian ja virran yksikkö (katselmus 1.1.2027): «6,9 KW» luettiin watteina, joten kuormanhallinta näki 6,9 W ja laturi olisi saanut täyden virran.

Kirjainkoko ja välilyönnit eivät ratkaise, paitsi milli ja mega: mW = 0,001 W, MW ja Mw = 1 000 000 W, ja «mw» on epäselvä.
🔴 Tuntematon tai puuttuva yksikkö → None, ei arvausta. Sama sääntö kuin palvelimella (src/services/mittayksikko.js). Puhdas.
"""


def _kerroin(yksikko, pohja):
    x = "".join(str(yksikko or "").split())
    if not x or x[-len(pohja):].lower() != pohja:
        return None
    alku = x[: -len(pohja)]
    if alku == "m":
        return 0.001 if x[1] == "W" else None
    return {"": 1.0, "k": 1000.0, "K": 1000.0, "M": 1_000_000.0}.get(alku)


def teho_kerroin(yksikko):
    """Kerroin wateiksi tai None."""
    return _kerroin(yksikko, "w")


def energia_kerroin(yksikko):
    """Kerroin kilowattitunneiksi tai None."""
    k = _kerroin(yksikko, "wh")
    return None if k is None else k / 1000.0


def virta_kerroin(yksikko):
    """Kerroin ampeereiksi tai None."""
    return {"A": 1.0, "a": 1.0, "mA": 0.001, "ma": 0.001}.get("".join(str(yksikko or "").split()))
