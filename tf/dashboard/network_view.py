"""Project Azure network relationships from IDs within one State only."""

import re


def segment(value, part):
    match = re.search(
        "/" + part + r"/([a-zA-Z0-9_.()-]+)(?:/|$)", value or "", re.IGNORECASE
    )
    return match[1] if match else ""


def network_view(state):
    groups = {}
    for r in state["resources"]:
        if r["mode"] != "managed" or r["type"] != "azurerm_network_security_group":
            continue
        for instance in r["instances"]:
            if instance.get("deposed"):
                continue
            a = instance.get("attributes") or {}
            if a.get("id"):
                groups[a["id"].lower()] = {
                    "location": ""
                    if any(
                        p and p[0].get("value") == "location"
                        for p in instance.get("sensitive_attributes", [])
                    )
                    else a.get("location", ""),
                    "link": len(groups),
                }

    def describe(t, a, sensitive):
        info = {}

        def get(k):
            return "" if k in sensitive else a.get(k) or ""

        rid = get("id")
        if t == "azurerm_subnet_network_security_group_association":
            subnet = get("subnet_id")
            rid = get("network_security_group_id")
            info.update(
                subnet=segment(subnet, "subnets"),
                vnet=segment(subnet, "virtualNetworks"),
                subnetRG=segment(subnet, "resourceGroups"),
            )
        elif t == "azurerm_network_security_rule":
            rid = re.split("/securityRules/", rid, flags=re.IGNORECASE)[0]
            ports = get("destination_port_range") or ", ".join(
                get("destination_port_ranges")
            )
            info.update(
                priority=get("priority"),
                direction=get("direction"),
                access=get("access"),
                protocol=get("protocol"),
                ports=ports,
            )
        elif t != "azurerm_network_security_group":
            return info
        info.update(
            nsg=segment(rid, "networkSecurityGroups"),
            nsgRG=segment(rid, "resourceGroups"),
        )
        group = groups.get(rid.lower())
        if group is not None:
            info["link"] = group["link"]
            info["region"] = group["location"]
        return info

    return describe
