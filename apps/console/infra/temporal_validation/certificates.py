"""Issue short-lived isolated validation material into a private local folder."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

SERVER_NAME = "aigp-temporal-validation.internal"


def material(*, now=None):
    # The deployed host imports SERVER_NAME only. Certificate issuance belongs
    # to the owner workstation and must not add crypto to the runtime bundle.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = now or datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Certificate issue time must be timezone aware")
    now = now.astimezone(UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "AIGP isolated validation CA")])
    ca = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(hours=48))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=False, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
            encipher_only=False, decipher_only=False,
        ), critical=True).sign(ca_key, hashes.SHA256())
    )
    values = {"ca.pem": ca.public_bytes(serialization.Encoding.PEM)}
    for label in ("server", "a-reader", "b-reader", "a-worker", "b-worker"):
        key = ec.generate_private_key(ec.SECP256R1())
        common_name = SERVER_NAME if label == "server" else "aigp-validation-" + label.replace("-", ":", 1)
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)]))
            .issuer_name(ca.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(hours=48))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([
                ExtendedKeyUsageOID.SERVER_AUTH if label == "server" else ExtendedKeyUsageOID.CLIENT_AUTH
            ]), critical=True)
        )
        if label == "server":
            cert = cert.add_extension(x509.SubjectAlternativeName([x509.DNSName(SERVER_NAME)]), critical=False)
        values[label + ".pem"] = cert.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
        values[label + "-key.pem"] = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        )
    # The CA private key is deliberately discarded; grants cannot be minted later.
    return values


def write_material(directory: Path, *, now=None):
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    for name, value in material(now=now).items():
        path = directory / name
        path.write_bytes(value)
        path.chmod(0o600)
