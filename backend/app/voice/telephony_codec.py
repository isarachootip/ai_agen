"""Pure-Python ITU-T G.711 mu-law (8kHz) <-> PCM16 (16kHz/24kHz) telephony codec.

Zero native dependencies (compatible with Python 3.12/3.13 without `audioop` or `ffmpeg`).
"""

from array import array

_ULAW_BIAS = 0x84
_ULAW_CLIP = 32635


def _decode_ulaw_byte(u_byte: int) -> int:
    u = (~u_byte) & 0xFF
    sign = u & 0x80
    exponent = (u >> 4) & 0x07
    mantissa = u & 0x0F
    sample = ((mantissa << 3) + _ULAW_BIAS) << exponent
    sample -= _ULAW_BIAS
    return -sample if sign else sample


def _encode_pcm16_sample(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    mag = -sample if sample < 0 else sample
    if mag > _ULAW_CLIP:
        mag = _ULAW_CLIP
    mag += _ULAW_BIAS
    exponent = 7
    exp_mask = 0x4000
    while exponent > 0 and (mag & exp_mask) == 0:
        exponent -= 1
        exp_mask >>= 1
    mantissa = (mag >> (exponent + 3)) & 0x0F
    return (~(sign | (exponent << 4) | mantissa)) & 0xFF


# Precomputed O(1) lookup tables built once at import time
_ULAW_TO_PCM16: tuple[int, ...] = tuple(_decode_ulaw_byte(b) for b in range(256))
_PCM16_TO_ULAW: bytes = bytes(
    _encode_pcm16_sample(i - 65536 if i >= 32768 else i) for i in range(65536)
)


def decode_mulaw_to_pcm16(ulaw_bytes: bytes) -> bytes:
    """Decode 8-bit G.711 mu-law bytes into signed 16-bit little-endian PCM."""
    if not ulaw_bytes:
        return b""
    out = array("h", (_ULAW_TO_PCM16[b] for b in ulaw_bytes))
    return out.tobytes()


def encode_pcm16_to_mulaw(pcm16_bytes: bytes) -> bytes:
    """Encode signed 16-bit little-endian PCM bytes into 8-bit G.711 mu-law."""
    usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
    if usable <= 0:
        return b""
    samples = array("h")
    samples.frombytes(pcm16_bytes[:usable])
    table = _PCM16_TO_ULAW
    return bytes(table[s & 0xFFFF] for s in samples)


def mulaw_8k_to_pcm16_16k(ulaw_bytes: bytes) -> bytes:
    """Convert 8kHz G.711 mu-law (Twilio inbound) to 16kHz PCM16 (Gemini Live input)."""
    n = len(ulaw_bytes)
    if n == 0:
        return b""
    table = _ULAW_TO_PCM16
    decoded = [table[b] for b in ulaw_bytes]
    upsampled = array("h", [0] * (n * 2))
    for i in range(n - 1):
        cur = decoded[i]
        nxt = decoded[i + 1]
        upsampled[i * 2] = cur
        upsampled[i * 2 + 1] = (cur + nxt) >> 1
    last = decoded[n - 1]
    upsampled[(n - 1) * 2] = last
    upsampled[(n - 1) * 2 + 1] = last
    return upsampled.tobytes()


def pcm16_24k_to_mulaw_8k(pcm24k_bytes: bytes) -> bytes:
    """Convert 24kHz PCM16 (Gemini Live output) to 8kHz G.711 mu-law (Twilio outbound)."""
    usable = len(pcm24k_bytes) - (len(pcm24k_bytes) % 6)
    if usable <= 0:
        return b""
    samples = array("h")
    samples.frombytes(pcm24k_bytes[:usable])
    table = _PCM16_TO_ULAW
    out = bytearray(len(samples) // 3)
    for idx in range(len(out)):
        base = idx * 3
        avg = (samples[base] + samples[base + 1] + samples[base + 2]) // 3
        out[idx] = table[avg & 0xFFFF]
    return bytes(out)
