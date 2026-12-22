"""ISO 4217 currency codes and forex pair names.

Active national and regional currencies only. Metals, fund codes and test codes
are left out.
"""

ISO_4217 = frozenset(
    """
    AED AFN ALL AMD AOA ARS AUD AWG AZN BAM BBD BDT BHD BIF BMD BND BOB BRL BSD
    BTN BWP BYN BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP
    ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS
    INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR
    LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN
    NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD
    SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY
    TTD TWD TZS UAH UGX USD UYU UZS VED VES VND VUV WST XAF XCD XCG XOF XPF YER
    ZAR ZMW ZWG
    """.split()
)


def iso_currency(value) -> str:
    """Return the code in capitals, or raise if it is not an ISO 4217 currency."""
    code = value.strip().upper() if isinstance(value, str) else ""
    if code not in ISO_4217:
        raise ValueError(f"{value!r} is not an ISO 4217 currency code.")
    return code


def parse_pair(value) -> tuple[str, str]:
    """Split 'GBPJPY' or 'GBP/JPY' into its base and quote currencies."""
    text = value.strip().upper() if isinstance(value, str) else ""
    if len(text) == 7 and text[3] == "/":
        text = text[:3] + text[4:]
    if len(text) != 6:
        raise ValueError("A pair is two currency codes, such as GBPUSD.")
    base, quote = iso_currency(text[:3]), iso_currency(text[3:])
    if base == quote:
        raise ValueError("A pair needs two different currencies.")
    return base, quote
