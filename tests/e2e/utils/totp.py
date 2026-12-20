import base64
import hashlib
import hmac
import struct
import time

_TOTP_PERIOD_SECONDS = 30
_TOTP_DIGITS = 6

_last_window_by_secret: dict[str, int] = {}


def generate_totp(secret: str, timestamp: float | None = None) -> str:
    padded = secret.upper() + "=" * (-len(secret) % 8)
    key = base64.b32decode(padded)
    if timestamp is None:
        counter = int(time.time() // _TOTP_PERIOD_SECONDS)
        while _last_window_by_secret.get(secret) == counter:
            time.sleep((counter + 1) * _TOTP_PERIOD_SECONDS - time.time())
            counter = int(time.time() // _TOTP_PERIOD_SECONDS)
        _last_window_by_secret[secret] = counter
    else:
        counter = int(timestamp // _TOTP_PERIOD_SECONDS)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{code % 10**_TOTP_DIGITS:0{_TOTP_DIGITS}d}"
