"""Separate privileged schema/namespace operations; never runs during server startup."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from datetime import timedelta

if __package__:
    from .entrypoint import secret
else:
    from entrypoint import secret

DATABASES = ("temporal", "temporal_visibility")
CA_FILE = "/opt/aigp/rds-ca.pem"


def database_options(admin, host):
    if set(admin) != {"username", "password"} or admin["username"] != "aigp_migration":
        raise ValueError("Separate migration identity required")
    if not re.fullmatch(r"[a-z0-9.-]+\.rds\.amazonaws\.com", host):
        raise ValueError("Approved RDS endpoint required")
    return dict(host=host, port=5432, user=admin["username"], password=admin["password"],
                sslmode="verify-full", sslrootcert=CA_FILE, connect_timeout=10)


def schema(admin, runtime, host, *, connect=None, run=None):
    import psycopg
    from psycopg import sql
    connect = connect or psycopg.connect
    run = run or subprocess.run
    options = database_options(admin, host)
    versions = {}
    if set(runtime) != {"username", "password"} or runtime["username"] != "aigp_runtime" or not 32 <= len(runtime["password"]) <= 128:
        raise ValueError("Least privileged runtime database identity required")
    with connect(dbname="postgres", autocommit=True, **options) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(742917031)")
            try:
                cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (runtime["username"],))
                if cursor.fetchone() is None:
                    cursor.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION").format(
                        sql.Identifier(runtime["username"]), sql.Literal(runtime["password"])))
                else:
                    # Existing roles are not silently adopted or reset.
                    cursor.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication FROM pg_roles WHERE rolname = %s",
                                   (runtime["username"],))
                    if any(cursor.fetchone()):
                        raise ValueError("Runtime database identity is overprivileged")
                for database in DATABASES:
                    cursor.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (database,))
                    owner = cursor.fetchone()
                    if owner is None:
                        cursor.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(
                            sql.Identifier(database), sql.Identifier(admin["username"])))
                    elif owner[0] != admin["username"]:
                        raise ValueError("Database belongs to another owner")
                    cursor.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database)))
                    cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                        sql.Identifier(database), sql.Identifier(runtime["username"])))
                    with connect(dbname=database, autocommit=True, **options) as database_connection:
                        with database_connection.cursor() as database_cursor:
                            database_cursor.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
                            database_cursor.execute("SELECT to_regclass('public.schema_version')")
                            initialized = database_cursor.fetchone()[0] is not None
                    env = {**os.environ, "SQL_HOST": host, "SQL_PORT": "5432", "SQL_DATABASE": database,
                        "SQL_USER": admin["username"], "SQL_PASSWORD": admin["password"], "SQL_PLUGIN": "postgres12",
                        "SQL_TLS": "true", "SQL_TLS_CA_FILE": CA_FILE, "SQL_TLS_SERVER_NAME": host,
                        "SQL_TLS_DISABLE_HOST_VERIFICATION": "false"}
                    commands = [] if initialized else [["setup-schema", "--version", "0.0"]]
                    kind = "temporal" if database == "temporal" else "visibility"
                    commands.append(["update-schema", "--schema-dir", f"/opt/aigp/schema/postgresql/v12/{kind}/versioned"])
                    for args in commands:
                        result = run(["/usr/local/bin/temporal-sql-tool", *args], env=env,
                                     capture_output=True, timeout=180, check=False)
                        if result.returncode != 0:
                            raise RuntimeError("Pinned Temporal schema migration failed")
                    with connect(dbname=database, autocommit=True, **options) as database_connection:
                        with database_connection.cursor() as database_cursor:
                            user = sql.Identifier(runtime["username"])
                            database_cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(user))
                            database_cursor.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(user))
                            database_cursor.execute(sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(user))
                            # Runtime reads schema versions; only the migration role
                            # can change them, or create/alter/drop schema objects.
                            for table in ("schema_version", "schema_update_history"):
                                database_cursor.execute(sql.SQL("REVOKE INSERT, UPDATE, DELETE ON {} FROM {}").format(
                                    sql.Identifier(table), user))
                            database_cursor.execute(sql.SQL("REVOKE CREATE ON SCHEMA public FROM {}").format(user))
                            database_cursor.execute("SELECT curr_version, min_compatible_version FROM schema_version")
                            current = database_cursor.fetchone()
                            if current is None:
                                raise ValueError("Authoritative Temporal schema version is missing")
                            versions[database] = {"current_version": current[0], "minimum_compatible_version": current[1]}
            finally:
                cursor.execute("SELECT pg_advisory_unlock(742917031)")
    return versions


def namespace_spec(raw):
    values = json.loads(raw)
    if not isinstance(values, list) or not 1 <= len(values) <= 64 or len(set(values)) != len(values):
        raise ValueError("Bounded unique namespace list required")
    if any(not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,127}", value) or value == "temporal-system" for value in values):
        raise ValueError("Exact application namespace names required")
    return values


async def namespaces(credentials, values, endpoint, server_name, owner):
    from google.protobuf.duration_pb2 import Duration
    from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest, RegisterNamespaceRequest
    from temporalio.client import Client, TLSConfig
    from temporalio.service import RPCError, RPCStatusCode
    if set(credentials) != {"certificate", "private_key", "server_ca"}:
        raise ValueError("Exact short-lived bootstrap client material required")
    if not re.fullmatch(r"[a-z][a-z0-9.-]+:7233", endpoint) or not owner:
        raise ValueError("Private approved service endpoint and ownership required")
    client = await Client.connect(endpoint, namespace=values[0], tls=TLSConfig(domain=server_name,
        server_root_ca_cert=credentials["server_ca"].encode(), client_cert=credentials["certificate"].encode(),
        client_private_key=credentials["private_key"].encode()))
    for namespace in values:
        try:
            existing = await client.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=namespace),
                                                                        timeout=timedelta(seconds=10))
            if existing.namespace_info.data.get("aigp:owner-ref") != owner:
                raise ValueError("Existing namespace belongs to another owner")
        except RPCError as error:
            if error.status != RPCStatusCode.NOT_FOUND:
                raise
            await client.workflow_service.register_namespace(RegisterNamespaceRequest(
                namespace=namespace, description="AIGP application workflow namespace",
                workflow_execution_retention_period=Duration(seconds=14 * 86_400),
                data={"aigp:owner-ref": owner}), timeout=timedelta(seconds=20))


def main(args):
    if args == ["schema"]:
        versions = schema(secret("MIGRATION_DATABASE"), secret("RUNTIME_DATABASE"), os.environ["DATABASE_HOST"])
        phase, count = "schema-ready", 2
    elif args == ["namespaces"]:
        values = namespace_spec(os.environ["BOOTSTRAP_NAMESPACES_JSON"])
        asyncio.run(namespaces(secret("BOOTSTRAP_CLIENT"), values, os.environ["TEMPORAL_ENDPOINT"],
                               os.environ["FRONTEND_SERVER_NAME"], os.environ["AIGP_OWNER_REF"]))
        phase, count = "namespace-ready-revoke-bootstrap-grant", len(values)
    else:
        raise ValueError("Explicit schema or namespaces bootstrap phase required")
    receipt = {"schema": "aigp.temporal.bootstrap-receipt.v1", "phase": phase, "count": count,
        "temporal_server_version": "1.32.1", "production_accepted": False}
    if args == ["schema"]:
        receipt.update({"database_host": os.environ["DATABASE_HOST"], "schema_versions": versions})
    else:
        receipt.update({"owner_ref": os.environ["AIGP_OWNER_REF"], "namespaces": values})
    print(json.dumps(receipt, sort_keys=True))
