"""Tunnistaa pyynnön, joka tulee tältä samalta laitteelta (Home Assistant tai Music Assistant isännän verkossa).

Docker vaihtaa isännältä osoitteeseen 172.30.32.1 lähtevän pyynnön lähettäjäksi laitteen oman osoitteen, tavallisesti kotiverkon osoitteen:
sääntö `POSTROUTING -s 172.30.32.0/23 ! -o hassio -j MASQUERADE` osuu myös isännän sisäiseen liikenteeseen (Niko 27.12.2026: asennus onnistui,
mutta jokainen Klevran pyyntö torjuttiin). Kotiverkon toinen laite ei voi avata TCP-yhteyttä tämän laitteen omalla osoitteella.
"""

from __future__ import annotations

import ipaddress

import ifaddr


def omat_osoitteet():
    """Laitteen omat IPv4-osoitteet ilman loopbackia. Luetaan joka kerta: osoite voi vaihtua."""
    return {ip.ip for sovitin in ifaddr.get_adapters() for ip in sovitin.ips
            if ip.is_IPv4 and not ipaddress.ip_address(ip.ip).is_loopback}


def tama_laite(osoite):
    try:
        return osoite in omat_osoitteet()
    except OSError:
        return False
