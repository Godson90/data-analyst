"""Property tests over the compiled ARM of infra/main.bicep. Later infra tasks add assertions."""

import pytest

from .conftest import resources

ANY_SOURCE = {"internet", "*", "0.0.0.0/0"}
PRIVATE_ONLY = [
    "Microsoft.KeyVault/vaults",
    "Microsoft.Storage/storageAccounts",
    "Microsoft.DBforPostgreSQL/flexibleServers",
]


def _public_access(r: dict):
    props = r.get("properties", {})
    if r["type"] == "Microsoft.DBforPostgreSQL/flexibleServers":
        return props.get("network", {}).get("publicNetworkAccess")
    return props.get("publicNetworkAccess")


@pytest.mark.parametrize("type_", PRIVATE_ONLY)
def test_public_network_access_is_disabled(arm, type_):
    found = resources(arm, type_)
    assert found, f"no {type_} in the template (a rename would silently disable this check)"
    for r in found:
        assert _public_access(r) == "Disabled", (
            f"{r['name']} must have public network access Disabled"
        )


def _rules(nsg: dict) -> list[dict]:
    inline = nsg.get("properties", {}).get("securityRules", [])
    return [x.get("properties", {}) for x in inline]


def test_no_nsg_allows_inbound_from_the_internet(arm):
    nsgs = resources(arm, "Microsoft.Network/networkSecurityGroups")
    assert nsgs, "no NSG in the template"
    rules = [p for n in nsgs for p in _rules(n)]
    rules += [
        r.get("properties", {})
        for r in resources(arm, "Microsoft.Network/networkSecurityGroups/securityRules")
    ]
    for p in rules:
        if p.get("access") == "Allow" and p.get("direction", "Inbound") == "Inbound":
            sources = [p.get("sourceAddressPrefix", ""), *p.get("sourceAddressPrefixes", [])]
            assert not {str(x).lower() for x in sources} & ANY_SOURCE, p


def test_psrule_parameter_file_supplies_every_required_parameter(arm):
    """infra/main.psrule.parameters.json is PSRule's only way to expand main.bicep."""
    import json

    from .conftest import ROOT

    pf = json.loads((ROOT / "infra" / "main.psrule.parameters.json").read_text())
    assert (ROOT / "infra" / pf["metadata"]["template"]).is_file()
    required = {
        k for k, v in arm["parameters"].items() if "defaultValue" not in v and not v.get("nullable")
    }
    assert required <= set(pf["parameters"]), required - set(pf["parameters"])


def _prefix(expr: str, defaults: dict) -> str:
    """Evaluate a compiled (possibly nested) cidrSubnet expression against the default prefix."""
    import ipaddress
    import re

    net = ipaddress.ip_network(defaults["addressPrefix"])
    expr = expr.strip("[]").replace("parameters('addressPrefix')", f"'{net}'")
    pat = re.compile(r"cidrSubnet\('([^']+)', (\d+), (\d+)\)")
    while m := pat.search(expr):
        sub = list(ipaddress.ip_network(m[1]).subnets(new_prefix=int(m[2])))[int(m[3])]
        expr = expr[: m.start()] + f"'{sub}'" + expr[m.end() :]
    return expr.strip("'")


def _vnets(arm):
    """(vnet, subnet name -> properties with addressPrefix evaluated) for hub and spoke."""
    out = []
    for deployment in resources(arm, "Microsoft.Resources/deployments"):
        inner = deployment.get("properties", {}).get("template", {})
        defaults = {k: v.get("defaultValue") for k, v in inner.get("parameters", {}).items()}
        for v in resources(inner, "Microsoft.Network/virtualNetworks"):
            subs = {}
            for sn in v["properties"]["subnets"]:
                props = dict(sn["properties"])
                props["addressPrefix"] = _prefix(props["addressPrefix"], defaults)
                subs[sn["name"]] = props
            out.append((v, subs))
    return out


def _by_kind(arm):
    vnets = _vnets(arm)
    assert len(vnets) == 2
    hub = next(s for _, s in vnets if "AzureFirewallSubnet" in s)
    spoke = next(s for _, s in vnets if "snet-aca" in s)
    return hub, spoke


def test_hub_and_spoke_vnets_exist_with_expected_subnets(arm):
    hub, spoke = _by_kind(arm)
    assert hub["AzureFirewallSubnet"]["addressPrefix"] == "10.10.0.0/26"
    assert hub["AzureFirewallManagementSubnet"]["addressPrefix"] == "10.10.0.64/26"
    assert hub["snet-appgw"]["addressPrefix"] == "10.10.1.0/24"
    assert hub["snet-ampls"]["addressPrefix"] == "10.10.2.0/27"
    assert "snet-app" not in spoke
    assert spoke["snet-aca"]["addressPrefix"] == "10.20.4.0/23"
    assert {"snet-data", "snet-pe"} <= set(spoke)


def test_peering_both_ways_without_gateway_transit(arm):
    peerings = resources(arm, "Microsoft.Network/virtualNetworks/virtualNetworkPeerings")
    assert len(peerings) == 2
    names = {p["name"] for p in peerings}
    assert any("vnetName" in n for n in names) and any("hubVnetName" in n for n in names), (
        "one peering per direction"
    )
    for p in peerings:
        props = p["properties"]
        assert props["allowForwardedTraffic"] is True
        assert not props.get("allowGatewayTransit")
        assert not props.get("useRemoteGateways")


def test_spoke_aca_subnet_is_delegated_and_routed_to_the_firewall(arm):
    aca = _by_kind(arm)[1]["snet-aca"]
    assert [d["properties"]["serviceName"] for d in aca["delegations"]] == [
        "Microsoft.App/environments"
    ]
    assert "routeTable" in aca
    (rt,) = resources(arm, "Microsoft.Network/routeTables")
    assert rt["properties"]["disableBgpRoutePropagation"] is True
    (route,) = rt["properties"]["routes"]
    assert route["properties"]["addressPrefix"] == "0.0.0.0/0"
    assert route["properties"]["nextHopType"] == "VirtualAppliance"


def test_all_eight_private_dns_zones_are_linked_to_both_vnets(arm):
    zones = resources(arm, "Microsoft.Network/privateDnsZones")
    links = resources(arm, "Microsoft.Network/privateDnsZones/virtualNetworkLinks")
    assert len(zones) == 1 and zones[0].get("copy"), "zones are a single copy loop in the hub"
    zone_list = []
    for d in resources(arm, "Microsoft.Resources/deployments"):
        inner = d.get("properties", {}).get("template", {})
        if resources(inner, "Microsoft.Network/privateDnsZones"):
            zone_list = inner["variables"]["zoneNames"]
    assert len(zone_list) == 8
    assert len(links) == 2 and all(link.get("copy") for link in links), (
        "one link loop in the hub and one in the spoke, each over all eight zones"
    )
    for need in (
        "privatelink.monitor.azure.com",
        "privatelink.oms.opinsights.azure.com",
        "privatelink.ods.opinsights.azure.com",
        "privatelink.agentsvc.azure-automation.net",
    ):
        assert need in zone_list, need


SPECIAL_SUBNETS = {"AzureFirewallSubnet", "AzureFirewallManagementSubnet"}


def test_every_subnet_except_the_firewall_subnets_has_an_nsg(arm):
    for subnets in _by_kind(arm):
        for name, props in subnets.items():
            if name in SPECIAL_SUBNETS:
                continue
            assert "networkSecurityGroup" in props, f"{name} has no NSG"


def test_every_nsg_has_an_explicit_inbound_deny_from_internet(arm):
    nsgs = resources(arm, "Microsoft.Network/networkSecurityGroups")
    assert len(nsgs) >= 2
    for n in nsgs:
        denies = [
            p
            for p in _rules(n)
            if p.get("access") == "Deny"
            and p.get("direction") == "Inbound"
            and str(p.get("sourceAddressPrefix", "")).lower() == "internet"
        ]
        assert denies, f"{n['name']} lacks an explicit Internet inbound deny"


def test_location_allows_commercial_and_government_regions(arm):
    allowed = set(arm["parameters"]["location"]["allowedValues"])
    assert {"eastus", "eastus2", "centralus", "usgovvirginia"} <= allowed
