"""Select display-safe output fields before embedding data in the local snapshot."""

import re

FIELDS = {
    "network_id",
    "private_subnet_ids",
    "public_subnet_ids",
    "name",
    "display_name",
    "location",
    "role",
    "folder_role",
    "team",
    "project",
    "resource_group_name",
    "database",
    "database_name",
    "db_host",
    "db_name",
    "db_port",
    "port",
    "host_name",
    "fqdn",
    "domain",
    "hostname",
    "static_ip",
    "pe_private_ip",
    "cpu",
    "memory",
    "max_replicas",
    "min_replicas",
    "endpoint",
    "web_url",
    "management_endpoint",
    "login_server",
    "key_vault_name",
    "app_insights_tracing_enabled",
    "graph_permission",
    "expiration_date",
    "connection_state",
    "pe_connection_name",
    "zone_name",
    "auth_type",
    "managed_api",
    "label",
    "image_prefix",
    "storage_account",
    "service_endpoint_name",
    "partner_name",
    "share",
    "path",
    "folder_path",
    "mount_path",
    "primary",
    "sku",
    "tier",
    "capacity",
    "region",
    "id",
    "application_id",
    "principal_id",
    "client_id",
    "graph_application_id",
    "target_resource_id",
    "workspace_id",
    "app_role_id",
    "principal_object_id",
    "resource_object_id",
    "tenant_id",
    "gateway_id",
    "fabric_mpe_id",
    "site_id",
    "zone_id",
    "customer_id",
}
WORKLOAD_FIELDS = {
    "environment",
    "team_name",
    "workload_type",
    "size_tier",
    "network_exposure",
}
BLOCK = re.compile(
    r"password|passwd|connection.trigger|connection.string|app.insights.connection|instrumentation.key|api.key|token|secret|subscription.key|signature|credential|private.key|access.key|shared.key|authorization|^sas$|(?:^|[_.-])keys?$|(?:primary|secondary|sas)key$|^db_user$",
    re.IGNORECASE,
)


def project(name, meta, fields):
    if meta.get("sensitive", False) is not False or BLOCK.search(name):
        return None
    hidden = False

    def visit(v, key, depth=0):
        nonlocal hidden
        if isinstance(v, dict):
            out = {}
            for field, val in v.items():
                if BLOCK.search(field) or not re.fullmatch(
                    r"[\w .:/()|-]{1,170}", field
                ):
                    hidden = True
                    continue
                child = visit(val, field, depth + 1)
                if child is not None:
                    out[field] = child
            return out if out or not v else None
        if isinstance(v, list):
            out = [item for x in v if (item := visit(x, key, depth)) is not None]
            return out if out or not v else None
        if (
            (depth > 0 and key in FIELDS)
            or (depth == 2 and name == "workloads" and key in WORKLOAD_FIELDS)
            or (depth == 0 and name in fields.get("scalars", ()))
            # A map of labels may have dynamic keys, but grants no access to nested fields.
            or (depth == 1 and name in fields.get("maps", ()))
        ):
            if isinstance(v, (int, float, bool)):
                return v
            if (
                name in fields.get("multiline", ())
                and name in fields.get("scalars", ())
                and isinstance(v, str)
                and len(v) <= 16000
                and not BLOCK.search(v)
                and not re.search(r"(?i)bearer |-----BEGIN|[?&]sig=|eyJ[\w-]+\.", v)
            ):
                return v
            if (
                isinstance(v, str)
                and len(v) <= 1024
                and re.fullmatch(r"[\w .:/(),+*-]*", v)
                and not BLOCK.search(v)
                and not re.search(r"(?i)bearer |-----BEGIN|eyJ[\w-]+\.", v)
            ):
                return v
        hidden = True
        return None

    result = visit(meta.get("value"), name)
    if result is None:
        return None
    return {"data": result, "partial": hidden}
