"""🔌 KATKENNUT YHTEYS EI OLE PERUUTUS.

Music Assistantin kirjasto peruu odottavat vastaukset, kun sen yhteys katkeaa (music_assistant_client: disconnect → future.cancel()).
Odottaja saa CancelledErrorin, jota `except Exception` ei ota kiinni: se näyttää samalta kuin Home Assistantin sammuminen, ja koko työ loppuu ääneti.
"""
from __future__ import annotations

import asyncio


async def vastaus(tyo):
    """Odottaa vastausta. Katkennut yhteys → ConnectionError. Oman työn peruutus ja aikaraja kulkevat läpi sellaisinaan."""
    try:
        return await tyo
    except asyncio.CancelledError:
        t = asyncio.current_task()
        if t is None or t.cancelling():
            raise
        raise ConnectionError("yhteys katkesi") from None
