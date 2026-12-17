"""Owner-local production bootstrap; no public proxy or development server."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

ROOT = Path("/run/aigp")
MAX_SECRET = 65_536


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate secret fields")
        result[key] = value
    return result


def finite_json(raw):
    if len(raw) > MAX_SECRET:
        raise ValueError("Secret exceeds the bounded material budget")
    return json.loads(raw, object_pairs_hook=unique_object,
                      parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))


def secret(name, *, client=None, environ=None):
    env = os.environ if environ is None else environ
    arn, version, stage = (env.get(name + suffix, "") for suffix in ("_ARN", "_VERSION", "_STAGE"))
    if not re.fullmatch(r"arn:aws[a-z-]*:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+", arn):
        raise ValueError("An exact secret ARN is required")
    if not re.fullmatch(r"[A-Za-z0-9-]{32,64}", version):
        raise ValueError("An exact immutable secret version is required")
    if not re.fullmatch(r"aigp-[a-f0-9]{64}|AWSCURRENT", stage):
        raise ValueError("An approved immutable stage is required")
    if client is None:
        import boto3
        client = boto3.client("secretsmanager")
    value = client.get_secret_value(SecretId=arn, VersionId=version, VersionStage=stage)
    if value.get("ARN") != arn or value.get("VersionId") != version or stage not in value.get("VersionStages", ()):
        raise ValueError("Secret identity differs from the approved reference")
    result = finite_json(value["SecretString"])
    if not isinstance(result, dict):
        raise ValueError("Typed secret object required")
    return result


def private_file(name, text, *, root=ROOT):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / name
    with target.open("x", encoding="utf-8") as stream:
        stream.write(text)
    target.chmod(0o600)
    return str(target)


def tls_material(material, *, root=ROOT, now=None,
                 frontend_name="temporal.aigp.internal", internode_name="internode.temporal.aigp.internal"):
    expected = {"frontend_cert", "frontend_key", "client_ca", "internode_cert", "internode_key", "internode_ca"}
    if set(material) != expected or any(not isinstance(value, str) or len(value) > 16_384 for value in material.values()):
        raise ValueError("Exact production TLS fields required")
    if material["client_ca"] == material["internode_ca"]:
        raise ValueError("Client and server membership trust domains must be separate")
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.x509.oid import ExtendedKeyUsageOID
    now = now or datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Timezone-aware certificate validation time required")
    for purpose in ("frontend", "internode"):
        cert = x509.load_pem_x509_certificate(material[purpose + "_cert"].encode())
        authority = x509.load_pem_x509_certificate(material["client_ca" if purpose == "frontend" else "internode_ca"].encode())
        if (not authority.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
                or cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
                or now < authority.not_valid_before_utc or now >= authority.not_valid_after_utc
                or now < cert.not_valid_before_utc or cert.not_valid_after_utc <= now + timedelta(minutes=5)):
            raise ValueError("Current leaf and CA certificates are required")
        cert.verify_directly_issued_by(authority)
        expected_name = frontend_name if purpose == "frontend" else internode_name
        if expected_name not in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName):
            raise ValueError("Certificate does not cover the approved TLS name")
        key = serialization.load_pem_private_key(material[purpose + "_key"].encode(), password=None)
        if cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) != key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo):
            raise ValueError("Certificate and private key differ")
        usages = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        if ExtendedKeyUsageOID.SERVER_AUTH not in usages or (purpose == "internode" and ExtendedKeyUsageOID.CLIENT_AUTH not in usages):
            raise ValueError("Required certificate extended key usages are absent")
    return {name: private_file(name + ".pem", value, root=root) for name, value in material.items()}


def task_address(*, environ=None):
    env = os.environ if environ is None else environ
    uri = env.get("ECS_CONTAINER_METADATA_URI_V4", "")
    parsed = urlparse(uri)
    if parsed.scheme != "http" or parsed.hostname != "169.254.170.2" or parsed.port not in (None, 80) or not parsed.path.startswith("/v4/"):
        raise ValueError("Trusted ECS task metadata endpoint required")
    with urlopen(uri, timeout=5) as response:
        value = finite_json(response.read(MAX_SECRET + 1))
    addresses = [ip for network in value.get("Networks", ()) for ip in network.get("IPv4Addresses", ())]
    import ipaddress
    if len(addresses) != 1 or not ipaddress.ip_address(addresses[0]).is_private:
        raise ValueError("One private ECS task address required")
    return addresses[0]


def configuration(db, paths, *, host, task_ip, frontend_name, internode_name, root=ROOT):
    if set(db) != {"username", "password"} or db["username"] != "aigp_runtime" or not isinstance(db["password"], str) or not 32 <= len(db["password"]) <= 128:
        raise ValueError("The least privileged runtime database identity is required")
    if not re.fullmatch(r"[a-z0-9.-]+\.rds\.amazonaws\.com", host):
        raise ValueError("The approved RDS hostname is required")
    for name in (frontend_name, internode_name):
        if not re.fullmatch(r"[a-z][a-z0-9.-]{2,252}", name):
            raise ValueError("Verified TLS service name required")
    def store(database):
        return {"sql": {"pluginName": "postgres12", "databaseName": database, "connectAddr": host + ":5432",
            "connectProtocol": "tcp", "user": db["username"], "password": db["password"],
            "maxConns": 15, "maxIdleConns": 5, "maxConnLifetime": "1h",
            "tls": {"enabled": True, "caFile": "/opt/aigp/rds-ca.pem", "enableHostVerification": True, "serverName": host}}}
    def group(purpose, ca, server_name):
        return {"server": {"certFile": paths[purpose + "_cert"], "keyFile": paths[purpose + "_key"],
                          "clientCaFiles": [paths[ca]], "requireClientAuth": True},
                "client": {"serverName": server_name, "disableHostVerification": False, "rootCaFiles": [paths[ca]]}}
    services = {}
    for label, grpc_port, membership_port in (
        ("frontend", 7233, 6933), ("history", 7234, 6934), ("matching", 7235, 6935),
        ("internal-frontend", 7236, 6936), ("worker", 7239, 6939),
    ):
        services[label] = {"rpc": {"grpcPort": grpc_port, "membershipPort": membership_port, "bindOnIP": "0.0.0.0"}}
    return {"log": {"stdout": True, "level": "info"},
        "persistence": {"numHistoryShards": 128, "defaultStore": "default", "visibilityStore": "visibility",
                        "datastores": {"default": store("temporal"), "visibility": store("temporal_visibility")}},
        "global": {"membership": {"maxJoinDuration": "60s", "broadcastAddress": task_ip},
                   "tls": {"refreshInterval": "1m", "frontend": group("frontend", "client_ca", frontend_name),
                           "internode": group("internode", "internode_ca", internode_name)},
                   "metrics": {"prometheus": {"listenAddress": "0.0.0.0:8000", "handlerPath": "/metrics"}}},
        "services": services,
        "clusterMetadata": {"enableGlobalNamespace": False, "failoverVersionIncrement": 10,
            "masterClusterName": "aigp", "currentClusterName": "aigp",
            "clusterInformation": {"aigp": {"enabled": True, "initialFailoverVersion": 1,
                "rpcAddress": frontend_name + ":7233"}}},
        "dcRedirectionPolicy": {"policy": "noop"},
        "archival": {"history": {"state": "disabled"}, "visibility": {"state": "disabled"}},
        "namespaceDefaults": {"archival": {"history": {"state": "disabled"}, "visibility": {"state": "disabled"}}}}


def main():
    if len(sys.argv) > 1:
        if __package__:
            from .bootstrap import main as bootstrap_main
        else:
            from bootstrap import main as bootstrap_main
        return bootstrap_main(sys.argv[1:])
    paths = tls_material(secret("SERVER_MATERIAL"), frontend_name=os.environ["FRONTEND_SERVER_NAME"],
                         internode_name=os.environ["INTERNODE_SERVER_NAME"])
    policy = secret("CERTIFICATE_POLICY")
    private_file("certificate-policy.json", json.dumps(policy, sort_keys=True))
    cfg = configuration(secret("RUNTIME_DATABASE"), paths, host=os.environ["DATABASE_HOST"],
        task_ip=task_address(), frontend_name=os.environ["FRONTEND_SERVER_NAME"],
        internode_name=os.environ["INTERNODE_SERVER_NAME"])
    private_file("config.yaml", json.dumps(cfg))
    os.execv("/usr/local/bin/aigp-temporal", ["/usr/local/bin/aigp-temporal"])


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Fail closed without echoing provider errors which can include secrets.
        print("Production Temporal configuration or bootstrap failed; inspect the scoped audit event.", file=sys.stderr)
        raise SystemExit(1) from None
