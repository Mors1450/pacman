"""The companion's own HTTPS certificate: generated on this PC (ECDSA P-256, self-signed) with the `cryptography` package that
Pakman already ships for the Vault. No certificate authority is involved, so the phone's browser shows a warning the first
time; the PC shows the certificate's SHA-256 fingerprint so you can compare it with the one the phone's browser shows.

The key stays in Pakman's per-user data folder (%APPDATA%\\PacMan). It is reused across restarts so the fingerprint you
checked stays valid; "New certificate" on the Phone page replaces it (and every paired phone has to accept the new one)."""
from __future__ import annotations

import datetime
import hashlib
import ipaddress
import ssl
from pathlib import Path

from ... import paths

CERT, KEY = "companion_cert.pem", "companion_key.pem"


class CertError(Exception):
    pass


def fingerprint(cert_pem: bytes) -> str:
    der = ssl.PEM_cert_to_DER_cert(cert_pem.decode("ascii"))
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def _generate(host: str) -> tuple[bytes, bytes]:
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except ImportError as e:                                            # shipped with Pakman; only a broken install lacks it
        raise CertError("the 'cryptography' package is missing, so Pakman can't make its HTTPS certificate. "
                        "Reinstall Pakman; the companion stays off.") from e
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Pakman companion")])
    now = datetime.datetime.now(datetime.timezone.utc)
    alt = [x509.DNSName("pakman.local")]
    try:
        alt.append(x509.IPAddress(ipaddress.ip_address(host)))
    except ValueError:
        pass
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=730))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    return (cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def _valid(cert_pem: bytes) -> bool:
    try:
        from cryptography import x509
        c = x509.load_pem_x509_certificate(cert_pem)
        return c.not_valid_after_utc > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7)
    except Exception:  # noqa: BLE001 - unreadable/old: make a new one
        return False


def ensure(host: str, renew: bool = False, folder: Path | None = None) -> tuple[Path, Path, str]:
    """Returns (cert path, key path, fingerprint), creating the certificate the first time."""
    folder = Path(folder) if folder else paths.home()
    cp, kp = folder / CERT, folder / KEY
    if renew or not (cp.exists() and kp.exists()) or not _valid(cp.read_bytes()):
        cert, key = _generate(host)
        tmp = kp.with_suffix(".tmp")
        tmp.write_bytes(key)
        tmp.replace(kp)
        tmp = cp.with_suffix(".tmp")
        tmp.write_bytes(cert)
        tmp.replace(cp)
    return cp, kp, fingerprint(cp.read_bytes())


def server_context(cert: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert), str(key))
    return ctx
