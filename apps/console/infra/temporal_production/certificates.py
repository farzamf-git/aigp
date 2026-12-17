"""Private owner-local material preparation; issuing keys never enter server tasks."""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

if __package__:
    from .bootstrap import namespace_spec
else:
    from bootstrap import namespace_spec


def material(namespaces, *, frontend_name="temporal.aigp.internal",
             internode_name="internode.temporal.aigp.internal", now=None):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    values = namespace_spec(json.dumps(namespaces))
    now = now or datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("An authoritative timezone-aware issue time is required")
    now = now.astimezone(UTC)
    def private_key(key):
        return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode()
    def pem(cert):
        return cert.public_bytes(serialization.Encoding.PEM).decode()
    def authority(label):
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, label)])
        cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=180)).add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False), critical=True).sign(key, hashes.SHA256()))
        return key, cert
    frontend_ca_key, frontend_ca = authority("AIGP client and frontend trust authority")
    internode_ca_key, internode_ca = authority("AIGP private server membership trust authority")
    def issue(label, ca, ca_key, usages, *, dns=None, lifetime=timedelta(days=7)):
        key = ec.generate_private_key(ec.SECP256R1())
        builder = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, label)]))
            .issuer_name(ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + lifetime)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage(usages), critical=True))
        if dns:
            builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(dns)]), critical=False)
        cert = builder.sign(ca_key, hashes.SHA256())
        return cert, private_key(key)
    frontend, frontend_key = issue(frontend_name, frontend_ca, frontend_ca_key, [ExtendedKeyUsageOID.SERVER_AUTH], dns=frontend_name)
    internode, internode_key = issue(internode_name, internode_ca, internode_ca_key,
        [ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH], dns=internode_name)
    grants, clients = [], {}
    for namespace in values:
        for role in ("reader", "writer", "admin"):
            label = namespace + "-" + role
            cert, key = issue(label, frontend_ca, frontend_ca_key, [ExtendedKeyUsageOID.CLIENT_AUTH])
            clients[label] = {"certificate": pem(cert), "private_key": key, "server_ca": pem(frontend_ca)}
            grants.append({"fingerprint_sha256": cert.fingerprint(hashes.SHA256()).hex(),
                "namespaces": {namespace: role}, "bootstrap": False,
                "issued_at": now.isoformat(), "expires_at": (now + timedelta(days=7)).isoformat()})
    bootstrap, bootstrap_key = issue("aigp-short-lived-namespace-bootstrap", frontend_ca, frontend_ca_key,
        [ExtendedKeyUsageOID.CLIENT_AUTH], lifetime=timedelta(minutes=15))
    bootstrap_grant = {"fingerprint_sha256": bootstrap.fingerprint(hashes.SHA256()).hex(),
        "namespaces": {namespace: "admin" for namespace in values},
        "bootstrap": True, "issued_at": now.isoformat(), "expires_at": (now + timedelta(minutes=15)).isoformat()}
    def policy(items):
        return {"schema": "aigp.temporal.certificate-policy.v1", "grants": items}
    return {"server-material": {"frontend_cert": pem(frontend), "frontend_key": frontend_key,
        "client_ca": pem(frontend_ca), "internode_cert": pem(internode), "internode_key": internode_key,
        "internode_ca": pem(internode_ca)},
        "certificate-policy-bootstrap": policy([*grants, bootstrap_grant]),
        "certificate-policy-final": policy(grants),
        "bootstrap-client": {"certificate": pem(bootstrap), "private_key": bootstrap_key, "server_ca": pem(frontend_ca)},
        "runtime-database": {"username": "aigp_runtime", "password": secrets.token_urlsafe(48)},
        "clients": clients,
        "issuer-private-local-only": {"frontend_ca_private_key": private_key(frontend_ca_key),
            "internode_ca_private_key": private_key(internode_ca_key), "frontend_ca": pem(frontend_ca),
            "internode_ca": pem(internode_ca)}}


def write_material(directory, values):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    manifest = {}
    for label, value in values.items():
        raw = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
        path = directory / (label + ".json")
        with path.open("xb") as stream:
            stream.write(raw)
        path.chmod(0o600)
        manifest[label] = {"sha256": hashlib.sha256(raw).hexdigest(),
            "upload_allowed": label not in {"issuer-private-local-only", "clients"}}
    return manifest


def main():
    parser = argparse.ArgumentParser(description="Prepare private production workflow material locally; no AWS mutation.")
    parser.add_argument("--namespaces-json", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--frontend-name", default="temporal.aigp.internal")
    parser.add_argument("--internode-name", default="internode.temporal.aigp.internal")
    args = parser.parse_args()
    values = material(namespace_spec(args.namespaces_json), frontend_name=args.frontend_name, internode_name=args.internode_name)
    print(json.dumps(write_material(args.output, values), sort_keys=True))


if __name__ == "__main__":
    main()
