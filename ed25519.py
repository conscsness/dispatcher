"""Ed25519 signature check (RFC 8032), verification only, Python standard library only.
Used for update.json: Dispatcher carries the public key, the private key never leaves the publisher's computer.
The arithmetic follows the reference code in RFC 8032, section 6."""
import hashlib

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
I = pow(2, (P - 1) // 4, P)


def _add(a, b):
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    A, B = (y1 - x1) * (y2 - x2) % P, (y1 + x1) * (y2 + x2) % P
    C, Dd = 2 * t1 * t2 * D % P, 2 * z1 * z2 % P
    E, F, G, H = B - A, Dd - C, Dd + C, B + A
    return (E * F % P, G * H % P, F * G % P, E * H % P)


def _mul(s, p):
    q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            q = _add(q, p)
        p = _add(p, p)
        s >>= 1
    return q


def _equal(a, b):
    return (a[0] * b[2] - b[0] * a[2]) % P == 0 and (a[1] * b[2] - b[1] * a[2]) % P == 0


def _point(b):
    """The curve point of 32 bytes, or None."""
    if len(b) != 32:
        return None
    y = int.from_bytes(b, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else (0, y, 1, 0)
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P != 0:
        x = x * I % P
    if (x * x - x2) % P != 0:
        return None
    if (x & 1) != sign:
        x = P - x
    return (x, y, 1, x * y % P)


G_Y = 4 * pow(5, P - 2, P) % P
BASE = _point(G_Y.to_bytes(32, "little"))


def verify(public, message, signature):
    """True only when signature (64 bytes) is public's (32 bytes) signature of message."""
    try:
        if len(public) != 32 or len(signature) != 64:
            return False
        A, R = _point(bytes(public)), _point(bytes(signature[:32]))
        s = int.from_bytes(signature[32:], "little")
        if A is None or R is None or s >= L:
            return False
        h = int.from_bytes(hashlib.sha512(bytes(signature[:32]) + bytes(public) + bytes(message)).digest(), "little") % L
        return _equal(_mul(s, BASE), _add(R, _mul(h, A)))
    except Exception:
        return False
