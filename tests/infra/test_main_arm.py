"""Property tests over the compiled ARM of infra/main.bicep. Later infra tasks add assertions."""

import json
import re

import pytest

from .conftest import ROOT, resources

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


APPGW_NSG = "[format('nsg-{0}-appgw', parameters('name'))]"
APPGW_PORTS = {"80", "443"}


def _is_appgw_listener_exception(nsg: dict, p: dict) -> bool:
    """The single deliberate exception: the hub appgw NSG admits Internet TCP 80/443 only."""
    return (
        nsg.get("name") == APPGW_NSG
        and str(p.get("sourceAddressPrefix", "")).lower() == "internet"
        and not p.get("sourceAddressPrefixes")
        and p.get("protocol") == "Tcp"
        and str(p.get("destinationPortRange", "")) in APPGW_PORTS
        and not p.get("destinationPortRanges")
        and p.get("destinationAddressPrefix") in {"*", "VirtualNetwork"}
    )


def test_no_nsg_allows_inbound_from_the_internet(arm):
    nsgs = resources(arm, "Microsoft.Network/networkSecurityGroups")
    assert nsgs, "no NSG in the template"
    rules = [(n, p) for n in nsgs for p in _rules(n)]
    rules += [
        ({}, r.get("properties", {}))
        for r in resources(arm, "Microsoft.Network/networkSecurityGroups/securityRules")
    ]
    for nsg, p in rules:
        if p.get("access") == "Allow" and p.get("direction", "Inbound") == "Inbound":
            sources = [p.get("sourceAddressPrefix", ""), *p.get("sourceAddressPrefixes", [])]
            if {str(x).lower() for x in sources} & ANY_SOURCE:
                assert _is_appgw_listener_exception(nsg, p), (nsg.get("name"), p)


def test_appgw_nsg_internet_allows_are_exactly_tcp_80_and_443(arm):
    _, hub_t = _module(arm, "hub")
    by_name = {n["name"]: n for n in resources(hub_t, "Microsoft.Network/networkSecurityGroups")}
    inbound = [p for p in _rules(by_name[APPGW_NSG]) if p.get("access") == "Allow"]
    internet = [p for p in inbound if p["sourceAddressPrefix"] == "Internet"]
    assert {p["destinationPortRange"] for p in internet} == APPGW_PORTS
    assert all(_is_appgw_listener_exception(by_name[APPGW_NSG], p) for p in internet)
    assert {p["sourceAddressPrefix"] for p in inbound} == {
        "Internet",
        "GatewayManager",
        "AzureLoadBalancer",
    }
    assert [p for p in _rules(by_name[APPGW_NSG]) if p["access"] == "Deny"]


def test_the_internet_exception_does_not_cover_other_nsgs_or_ports(arm):
    base = {
        "access": "Allow",
        "direction": "Inbound",
        "protocol": "Tcp",
        "sourceAddressPrefix": "Internet",
        "destinationAddressPrefix": "*",
        "destinationPortRange": "443",
    }
    appgw = {"name": APPGW_NSG}
    assert _is_appgw_listener_exception(appgw, base)
    assert not _is_appgw_listener_exception({"name": "other"}, base)
    assert not _is_appgw_listener_exception(appgw, {**base, "destinationPortRange": "22"})
    assert not _is_appgw_listener_exception(appgw, {**base, "destinationPortRange": "*"})
    assert not _is_appgw_listener_exception(appgw, {**base, "protocol": "*"})


def test_psrule_parameter_file_supplies_every_required_parameter(arm):
    """infra/main.psrule.parameters.json is PSRule's only way to expand main.bicep."""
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


def _module(arm, name):
    (d,) = [r for r in resources(arm, "Microsoft.Resources/deployments") if r.get("name") == name]
    return d, d["properties"]["template"]


def test_peering_both_ways_without_gateway_transit(arm):
    _, spoke = _module(arm, "network")
    found = resources(spoke, "Microsoft.Network/virtualNetworks/virtualNetworkPeerings")
    assert len(found) == 2
    (to_hub,) = [p for p in found if "parameters('vnetName')" in p["name"]]
    (to_spoke,) = [p for p in found if "parameters('hubVnetName')" in p["name"]]
    peerings = [to_hub, to_spoke]
    # spoke -> hub: owned by the spoke VNet, remote is the hub id handed in by main
    assert to_hub["name"].startswith("[format('{0}/{1}', parameters('vnetName')")
    assert to_hub["properties"]["remoteVirtualNetwork"]["id"] == "[parameters('hubVnetId')]"
    # hub -> spoke: owned by the hub VNet, remote is the spoke VNet
    assert to_spoke["name"].startswith("[format('{0}/{1}', parameters('hubVnetName')")
    remote = to_spoke["properties"]["remoteVirtualNetwork"]["id"]
    assert "'Microsoft.Network/virtualNetworks'" in remote and "parameters('vnetName')" in remote
    for p in peerings:
        props = p["properties"]
        assert props["allowForwardedTraffic"] is True
        assert props["allowGatewayTransit"] is False
        assert props["useRemoteGateways"] is False
    # main feeds the spoke the hub's real VNet id and name
    d, _ = _module(arm, "network")
    params = d["properties"]["parameters"]
    assert params["hubVnetId"]["value"] == "[reference('hub').outputs.vnetId.value]"
    assert params["hubVnetName"]["value"] == "[reference('hub').outputs.vnetName.value]"


def test_spoke_aca_subnet_is_delegated_and_routed_to_the_firewall(arm):
    _hub, spoke = _by_kind(arm)
    aca = spoke["snet-aca"]
    assert [d["properties"]["serviceName"] for d in aca["delegations"]] == [
        "Microsoft.App/environments"
    ]
    assert "routeTable" in aca
    assert "routeTable" not in spoke["snet-data"]
    assert "routeTable" not in spoke["snet-pe"]
    (rt,) = resources(arm, "Microsoft.Network/routeTables")
    assert rt["properties"]["disableBgpRoutePropagation"] is True
    (route,) = rt["properties"]["routes"]
    assert route["properties"]["addressPrefix"] == "0.0.0.0/0"
    assert route["properties"]["nextHopType"] == "VirtualAppliance"
    assert route["properties"]["nextHopIpAddress"] == "[parameters('firewallPrivateIp')]"


# Public-cloud values of environment().suffixes, to resolve the compiled zone-name expressions.
PUBLIC_ZONE_EXPRESSIONS = {
    "[format('privatelink{0}', replace(environment().suffixes.keyvaultDns, 'vault', 'vaultcore'))]": (
        "privatelink.vaultcore.azure.net"
    ),
    "[format('privatelink.blob.{0}', environment().suffixes.storage)]": (
        "privatelink.blob.core.windows.net"
    ),
    "[format('privatelink.dfs.{0}', environment().suffixes.storage)]": (
        "privatelink.dfs.core.windows.net"
    ),
    "[if(equals(environment().name, 'AzureUSGovernment'), "
    "'privatelink.postgres.database.usgovcloudapi.net', "
    "'privatelink.postgres.database.azure.com')]": "privatelink.postgres.database.azure.com",
}
EXPECTED_ZONES = [
    "privatelink.vaultcore.azure.net",
    "privatelink.blob.core.windows.net",
    "privatelink.dfs.core.windows.net",
    "privatelink.postgres.database.azure.com",
    "privatelink.monitor.azure.com",
    "privatelink.oms.opinsights.azure.com",
    "privatelink.ods.opinsights.azure.com",
    "privatelink.agentsvc.azure-automation.net",
]


def _resolved_zone_names(hub: dict) -> list[str]:
    """Resolve the hub's zoneNames variable for the public cloud.

    The four environment()-derived expressions are matched by their exact compiled text (an
    unexpected change to an expression fails the lookup), then mapped to their public-cloud value.
    """
    out = []
    for item in hub["variables"]["zoneNames"]:
        if item.startswith("[variables("):
            var = item[len("[variables('") : -len("')]")]
            item = hub["variables"][var]
        out.append(PUBLIC_ZONE_EXPRESSIONS.get(item, item))
    return out


def test_all_eight_private_dns_zones_are_linked_to_both_vnets(arm):
    d_hub, hub = _module(arm, "hub")
    d_spoke, spoke = _module(arm, "network")
    assert _resolved_zone_names(hub) == EXPECTED_ZONES
    (zones,) = resources(hub, "Microsoft.Network/privateDnsZones")
    assert zones["copy"]["count"] == "[length(variables('zoneNames'))]"
    assert zones["name"] == "[variables('zoneNames')[copyIndex()]]"
    # the spoke links exactly the hub's zone list
    assert (
        d_spoke["properties"]["parameters"]["zoneNames"]["value"]
        == "[reference('hub').outputs.zoneNames.value]"
    )
    (hub_links,) = resources(hub, "Microsoft.Network/privateDnsZones/virtualNetworkLinks")
    (spoke_links,) = resources(spoke, "Microsoft.Network/privateDnsZones/virtualNetworkLinks")
    for links, zone_list, vnet_param in (
        (hub_links, "variables('zoneNames')", "name"),
        (spoke_links, "parameters('zoneNames')", "vnetName"),
    ):
        assert links["copy"]["count"] == f"[length({zone_list})]"
        assert links["name"].startswith(f"[format('{{0}}/{{1}}', {zone_list}[copyIndex()]")
        assert links["properties"]["registrationEnabled"] is False
        vnet_id = links["properties"]["virtualNetwork"]["id"]
        assert "'Microsoft.Network/virtualNetworks'" in vnet_id
        assert f"parameters('{vnet_param}')" in vnet_id
    # hub param `name` is the hub VNet name (main passes the -hub name), vnetName the spoke's
    assert "-hub" in d_hub["properties"]["parameters"]["name"]["value"]
    assert "-hub" not in d_spoke["properties"]["parameters"]["vnetName"]["value"]


def test_hub_appgw_and_ampls_subnets_have_separate_nsgs(arm):
    hub, _ = _by_kind(arm)
    appgw = hub["snet-appgw"]["networkSecurityGroup"]["id"]
    ampls = hub["snet-ampls"]["networkSecurityGroup"]["id"]
    assert appgw != ampls
    _, hub_t = _module(arm, "hub")
    by_name = {n["name"]: n for n in resources(hub_t, "Microsoft.Network/networkSecurityGroups")}
    assert len(by_name) == 2
    gm = [
        p
        for p in _rules(by_name["[format('nsg-{0}-appgw', parameters('name'))]"])
        if p.get("sourceAddressPrefix") == "GatewayManager"
    ]
    assert len(gm) == 1
    assert gm[0]["access"] == "Allow" and gm[0]["direction"] == "Inbound"
    assert gm[0]["destinationPortRange"] == "65200-65535" and gm[0]["protocol"] == "Tcp"
    assert not [
        p
        for p in _rules(by_name["[format('nsg-{0}-ampls', parameters('name'))]"])
        if p.get("access") == "Allow"
    ]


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


EXPECTED_EGRESS_FQDNS = {
    "login.microsoftonline.com",
    "*.login.microsoftonline.com",
    "*.login.microsoft.com",
    "login.microsoft.com",
    "*.identity.azure.net",
    "ghcr.io",
    "pkg-containers.githubusercontent.com",
    "mcr.microsoft.com",
    "*.data.mcr.microsoft.com",
    "packages.aks.azure.com",
    "acs-mirror.azureedge.net",
}


def test_firewall_is_basic_with_an_exact_fqdn_allow_list(arm):
    _, fw = _module(arm, "firewall")
    (firewall,) = resources(fw, "Microsoft.Network/azureFirewalls")
    assert firewall["properties"]["sku"] == {"name": "AZFW_VNet", "tier": "Basic"}
    assert firewall["properties"]["managementIpConfiguration"]
    (policy,) = resources(fw, "Microsoft.Network/firewallPolicies")
    assert policy["properties"]["sku"]["tier"] == "Basic"
    assert policy["properties"]["threatIntelMode"] == "Alert"
    pips = resources(fw, "Microsoft.Network/publicIPAddresses")
    assert len(pips) == 2
    for p in pips:
        assert p["sku"]["name"] == "Standard"
        assert p["properties"]["publicIPAllocationMethod"] == "Static"

    (group,) = resources(fw, "Microsoft.Network/firewallPolicies/ruleCollectionGroups")
    assert group["properties"]["priority"] == 200
    (coll,) = group["properties"]["ruleCollections"]
    assert coll["name"] == "allow-egress"
    assert coll["ruleCollectionType"] == "FirewallPolicyFilterRuleCollection"
    assert coll["priority"] == 210
    assert coll["action"]["type"] == "Allow"
    assert not [
        c
        for c in group["properties"]["ruleCollections"]
        if c["ruleCollectionType"] != "FirewallPolicyFilterRuleCollection"
        or any(r["ruleType"] == "NetworkRule" for r in c["rules"])
    ]
    fqdns = []
    for rule in coll["rules"]:
        assert rule["ruleType"] == "ApplicationRule"
        assert rule["protocols"] == [{"protocolType": "Https", "port": 443}]
        assert rule["sourceAddresses"] == ["[parameters('spokeAddressPrefix')]"]
        assert rule["targetFqdns"] == "[variables('egressFqdns')]"
        fqdns += fw["variables"]["egressFqdns"]
    assert "*" not in fqdns
    assert "[parameters('foundryHost')]" in fqdns
    assert set(fqdns) - {"[parameters('foundryHost')]"} == EXPECTED_EGRESS_FQDNS
    assert len(fqdns) == len(set(fqdns))


def test_firewall_fqdn_comes_from_the_foundry_endpoint(arm):
    """One source of truth: the firewall allow-list host is derived from foundryResourceEndpoint."""
    assert "foundryHost" not in arm["parameters"]
    (dep,) = [
        r for r in resources(arm, "Microsoft.Resources/deployments") if r["name"] == "firewall"
    ]
    host = dep["properties"]["parameters"]["foundryHost"]["value"]
    assert host == "[variables('foundryHost')]"
    assert (
        arm["variables"]["foundryHost"] == "[split(parameters('foundryResourceEndpoint'), '/')[2]]"
    )


def test_firewall_logs_to_the_workspace_with_resource_specific_tables(arm):
    _, fw = _module(arm, "firewall")
    (diag,) = resources(fw, "Microsoft.Insights/diagnosticSettings")
    assert diag["properties"]["workspaceId"] == "[parameters('workspaceId')]"
    assert diag["properties"]["logAnalyticsDestinationType"] == "Dedicated"
    cats = {x["category"] for x in diag["properties"]["logs"] if x.get("enabled")}
    assert {"AZFWApplicationRule", "AZFWNetworkRule", "AZFWThreatIntel"} <= cats


def test_spoke_route_next_hop_is_the_firewall_private_ip(arm):
    d, _ = _module(arm, "network")
    nh = d["properties"]["parameters"]["firewallPrivateIp"]["value"]
    assert nh == "[reference('firewall').outputs.privateIp.value]"
    fw_d, _ = _module(arm, "firewall")
    assert (
        fw_d["properties"]["parameters"]["spokeAddressPrefix"]["value"]
        == "[variables('spokeAddressPrefix')]"
    )


def test_workspace_is_private_and_query_access_is_a_parameter(arm):
    _, mon = _module(arm, "monitor")
    (ws,) = resources(mon, "Microsoft.OperationalInsights/workspaces")
    assert ws["properties"]["publicNetworkAccessForIngestion"] == "Disabled"
    assert ws["properties"]["publicNetworkAccessForQuery"] == "[parameters('queryAccess')]"
    qa = mon["parameters"]["queryAccess"]
    assert qa["defaultValue"] == "Disabled"
    assert set(qa["allowedValues"]) == {"Disabled", "Enabled"}
    d, _ = _module(arm, "monitor")
    assert (
        d["properties"]["parameters"]["queryAccess"]["value"]
        == "[parameters('monitorQueryAccess')]"
    )
    assert arm["parameters"]["monitorQueryAccess"]["defaultValue"] == "Disabled"


def test_ampls_is_private_only_with_an_endpoint_in_the_ampls_subnet(arm):
    _, mon = _module(arm, "monitor")
    (scope,) = resources(mon, "Microsoft.Insights/privateLinkScopes")
    modes = scope["properties"]["accessModeSettings"]
    assert modes["ingestionAccessMode"] == "PrivateOnly"
    assert modes["queryAccessMode"] == "PrivateOnly"
    assert resources(mon, "Microsoft.Insights/privateLinkScopes/scopedResources")
    (pe,) = resources(mon, "Microsoft.Network/privateEndpoints")
    conn = pe["properties"]["privateLinkServiceConnections"][0]["properties"]
    assert conn["groupIds"] == ["azuremonitor"]
    assert pe["properties"]["subnet"]["id"] == "[parameters('amplsSubnetId')]"
    (grp,) = resources(mon, "Microsoft.Network/privateEndpoints/privateDnsZoneGroups")
    assert len(grp["properties"]["privateDnsZoneConfigs"]) == 5
    d, _ = _module(arm, "monitor")
    p = d["properties"]["parameters"]
    assert p["amplsSubnetId"]["value"] == "[reference('hub').outputs.amplsSubnetId.value]"


def test_alerts_cover_audit_verification_and_budget(arm):
    _, al = _module(arm, "alerts")
    rules = resources(al, "Microsoft.Insights/scheduledQueryRules")
    assert len(rules) == 2
    queries = [r["properties"]["criteria"]["allOf"][0]["query"] for r in rules]
    assert all("audit_verify" in q and "ContainerAppConsoleLogs" in q for q in queries)
    assert sorted(r["properties"]["severity"] for r in rules) == [1, 2]
    assert all(r["properties"]["actions"]["actionGroups"] for r in rules)
    (ag,) = resources(al, "Microsoft.Insights/actionGroups")
    assert ag["properties"]["emailReceivers"][0]["emailAddress"] == "[parameters('alertEmail')]"
    (budget,) = resources(al, "Microsoft.Consumption/budgets")
    notes = budget["properties"]["notifications"]
    assert len(notes) == 3
    got = {(n["threshold"], n["thresholdType"]) for n in notes.values()}
    assert got == {(80, "Actual"), (100, "Actual"), (100, "Forecasted")}
    assert all(n["enabled"] and n["contactEmails"] for n in notes.values())
    # An explicit start date keeps a redeploy in a later month from changing the budget.
    assert "defaultValue" not in al["parameters"]["budgetStartDate"]
    assert "utcNow" not in str(al)


def test_alert_rule_details(arm):
    _, al = _module(arm, "alerts")
    by_sev = {
        r["properties"]["severity"]: r["properties"]
        for r in resources(al, "Microsoft.Insights/scheduledQueryRules")
    }
    failed, stale = by_sev[1], by_sev[2]
    q = failed["criteria"]["allOf"][0]["query"]
    assert "audit_verify" in q and "e.ok == false" in q
    for p in (failed, stale):
        assert p["scopes"] == ["[parameters('workspaceId')]"]
        assert p["evaluationFrequency"] == "PT5M"
        assert p["skipQueryValidation"] is True
    assert failed["windowSize"] == "PT15M"
    assert failed["muteActionsDuration"] == "PT1H"
    assert stale["autoMitigate"] is True
    assert "variables('staleSeconds')" in stale["overrideQueryTimeRange"]
    assert (
        al["variables"]["staleSeconds"] == "[add(mul(2, parameters('verifyIntervalSeconds')), 900)]"
    )
    names = [r["name"] for r in resources(al, "Microsoft.Insights/scheduledQueryRules")]
    assert all(n.startswith("[format('sqr-{0}-audit-verify-") for n in names), names
    _, mon = _module(arm, "monitor")
    (sc,) = resources(mon, "Microsoft.Insights/privateLinkScopes/scopedResources")
    assert "OperationalInsights/workspaces" in sc["properties"]["linkedResourceId"]


IDENTITY_NAMES = [
    "web",
    "api",
    "worker",
    "mcp-ledger",
    "mcp-vendor",
    "mcp-docs",
    "bootstrap",
    "loader",
    "appgw",
]
SECURE_PARAMS = ("authSecret", "entraWebClientSecret", "tlsCert")
CRYPTO_USER = "12338af0-0e69-4776-bea7-57ae8d297424"
SECRETS_USER = "4633458b-17de-408a-b874-0445c86b69e6"


def test_nine_user_assigned_identities_with_a_map_output(arm):
    _, ids = _module(arm, "identities")
    (res,) = resources(ids, "Microsoft.ManagedIdentity/userAssignedIdentities")
    assert (
        res["name"] == "[format('id-{0}-{1}', parameters('base'), variables('names')[copyIndex()])]"
    )
    assert ids["variables"]["names"] == IDENTITY_NAMES
    out = ids["outputs"]["identities"]["value"]
    assert set(out) == set(IDENTITY_NAMES)
    for key, entry in out.items():
        assert set(entry) == {"id", "principalId", "clientId", "name"}
        index = IDENTITY_NAMES.index(key)
        # every field of an entry must point at the identity with the same key (no index slips)
        for field, value in entry.items():
            assert f"variables('names')[{index}]" in value, (key, field, value)
            other = rf"variables\('names'\)\[(?!{index}\])"
            assert not re.search(other, value), (key, field)


def _assignments(arm):
    _, sec = _module(arm, "secrets")
    return sec, resources(sec, "Microsoft.Authorization/roleAssignments")


def _triple(r: dict, variables: dict) -> tuple[str, str, str]:
    """(principal identity key, role definition, scope resource name) of a compiled assignment."""
    principal = r["properties"]["principalId"]
    m = re.fullmatch(r"\[parameters\('identities'\)\.([a-z]+)\.principalId\]", principal)
    if m:
        who = m[1]
    else:
        assert principal == (
            "[parameters('identities')[variables('mcpServices')[copyIndex()]].principalId]"
        ), principal
        who = "mcp"
    role = r["properties"]["roleDefinitionId"]
    if role.startswith("[subscriptionResourceId(") :
        var = re.search(r"variables\('(\w+)'\)", role)[1]
        role = variables[var]  # the compiled GUID, checked against the expected built-in roles
    else:
        # the custom reader role is created by the user from infra/roles/*.json; only its id is a parameter
        assert role == "[variables('readerRole')]", role
        assert variables["readerRole"] == (
            "[subscriptionResourceId('Microsoft.Authorization/roleDefinitions', "
            "parameters('runTokenReaderRoleId'))]"
        )
        role = "custom"
    scope = re.fullmatch(
        r"\[resourceId\('Microsoft.KeyVault/vaults/(keys|secrets)', parameters\('vaultName'\), "
        r"'([a-z-]+)'\)\]",
        r["scope"],
    )
    assert scope, f"scope must be one key or secret, not the vault: {r['scope']}"
    return who, role, f"{scope[1]}:{scope[2]}"


def test_key_vault_role_assignments_are_exact_principal_role_scope_triples(arm):
    sec, found = _assignments(arm)
    assert sec["variables"]["cryptoUser"] == CRYPTO_USER  # Key Vault Crypto User
    assert sec["variables"]["secretsUser"] == SECRETS_USER  # Key Vault Secrets User
    assert sorted(_triple(r, sec["variables"]) for r in found) == sorted(
        [
            ("worker", CRYPTO_USER, "keys:run-token"),
            ("mcp", "custom", "keys:run-token"),  # looped over mcp-ledger, mcp-vendor, mcp-docs
            ("web", SECRETS_USER, "secrets:auth-secret"),
            ("web", SECRETS_USER, "secrets:entra-web-client-secret"),
            ("appgw", SECRETS_USER, "secrets:tls-cert"),
        ]
    )
    for r in found:
        assert r["properties"]["principalType"] == "ServicePrincipal"
        assert r["name"].startswith("[guid(")
        assert "scope" in r
    # nothing else in the whole template assigns a role at the vault (or any) scope
    assert len(resources(arm, "Microsoft.Authorization/roleAssignments")) == len(found) == 5


def test_run_token_key_is_ec_p256_with_an_expiry_and_rotation_notice(arm):
    _, sec = _module(arm, "secrets")
    (key,) = resources(sec, "Microsoft.KeyVault/vaults/keys")
    p = key["properties"]
    assert key["name"].endswith("'run-token')]")
    assert (p["kty"], p["curveName"], p["keyOps"]) == ("EC", "P-256", ["sign", "verify"])
    assert p["attributes"]["exp"] == (
        "[dateTimeToEpoch(format('{0}T00:00:00Z', parameters('runTokenKeyExpiry')))]"
    )
    assert p["rotationPolicy"]["attributes"]["expiryTime"] == "P1Y"
    (action,) = p["rotationPolicy"]["lifetimeActions"]
    assert action["trigger"]["timeBeforeExpiry"] == "P30D"
    assert action["action"]["type"] == "notify"
    # stable across deploys: required, no default, no utcNow
    assert "defaultValue" not in arm["parameters"]["runTokenKeyExpiry"]
    assert "defaultValue" not in sec["parameters"]["runTokenKeyExpiry"]
    assert "utcNow" not in json.dumps(sec)
    d, _ = _module(arm, "secrets")
    assert d["properties"]["parameters"]["runTokenKeyExpiry"]["value"] == (
        "[parameters('runTokenKeyExpiry')]"
    )


def test_deployment_creates_no_role_definition_and_takes_the_reader_role_id(arm):
    sec, _ = _assignments(arm)
    assert not resources(sec, "Microsoft.Authorization/roleDefinitions")
    assert not resources(arm, "Microsoft.Authorization/roleDefinitions")
    assert "defaultValue" not in arm["parameters"]["runTokenReaderRoleId"]
    assert "defaultValue" not in sec["parameters"]["runTokenReaderRoleId"]
    d, _ = _module(arm, "secrets")
    assert d["properties"]["parameters"]["runTokenReaderRoleId"]["value"] == (
        "[parameters('runTokenReaderRoleId')]"
    )
    assert sec["variables"]["mcpServices"] == ["mcp-ledger", "mcp-vendor", "mcp-docs"]
    pf = json.loads((ROOT / "infra" / "main.psrule.parameters.json").read_text())["parameters"]
    assert pf["runTokenReaderRoleId"]["value"] == "00000000-0000-0000-0000-000000000000"


def test_committed_public_key_reader_role_is_one_data_action():
    role = json.loads((ROOT / "infra" / "roles" / "run-token-public-key-reader.json").read_text())
    assert role["Actions"] == [] and role["NotActions"] == []
    assert role["DataActions"] == ["Microsoft.KeyVault/vaults/keys/read"]
    assert role["NotDataActions"] == []
    (scope,) = role["AssignableScopes"]
    assert scope == "/subscriptions/<subscription-id>/resourceGroups/<resource-group>"
    assert role["Name"].startswith("Run-token public key reader")


def _walk_outputs(template: dict):
    for name, o in template.get("outputs", {}).items():
        yield name, json.dumps(o)


def test_outputs_never_expose_a_secret(arm):
    _, sec = _module(arm, "secrets")
    assert set(sec["outputs"]) == {
        "runTokenKeyIdWithVersion",
        "runTokenKeyUrl",
        "tlsCertSecretId",
        "authSecretUri",
        "entraWebClientSecretUri",
    }
    main_outputs = set(arm["outputs"])
    assert {
        "identities",
        "runTokenKeyIdWithVersion",
        "runTokenKeyUrl",
        "tlsCertSecretId",
    } <= main_outputs
    allowed = re.compile(
        r"\.(keyUriWithVersion|secretUri|vaultUri)\b"
        r"|^\[reference\('\w+'\)\.outputs\.\w+\.value\]$"
    )
    for template in (arm, sec):
        for name, text in _walk_outputs(template):
            for secure in SECURE_PARAMS:
                assert f"parameters('{secure}')" not in text, (name, secure)
            assert "properties.value" not in text and "listSecret" not in text, name
            value = template["outputs"][name]["value"]
            if isinstance(value, str):
                assert allowed.search(value), (name, value)
            else:
                pytest.fail(f"output {name} must be a string expression, got {value!r}")
    # main re-exports only secrets-module outputs and identity/resource ids
    for name in ("runTokenKeyIdWithVersion", "runTokenKeyUrl", "tlsCertSecretId"):
        assert arm["outputs"][name]["value"].startswith("[reference('secrets')")
    for t in (arm, sec):
        for secure in SECURE_PARAMS:
            assert t["parameters"][secure]["type"] == "securestring"
            assert "defaultValue" not in t["parameters"][secure]


def test_secrets_come_from_secure_parameters_and_psrule_values_are_fake(arm):
    _, sec = _module(arm, "secrets")
    values = {
        r["name"].split("'")[-2]: r["properties"]
        for r in resources(sec, "Microsoft.KeyVault/vaults/secrets")
    }
    assert values["auth-secret"]["value"] == "[parameters('authSecret')]"
    assert values["entra-web-client-secret"]["value"] == "[parameters('entraWebClientSecret')]"
    assert values["tls-cert"]["value"] == "[parameters('tlsCert')]"
    assert values["tls-cert"]["contentType"] == "application/x-pkcs12"
    pf = json.loads((ROOT / "infra" / "main.psrule.parameters.json").read_text())["parameters"]
    assert set(SECURE_PARAMS) <= set(pf)
    assert "BEGIN" not in json.dumps(pf)
    for name in SECURE_PARAMS:
        value = pf[name]["value"]
        assert value == f"psrule-fake-{name}-placeholder", name
        # not valid-looking base64 (hyphens are outside the base64 alphabet), so never a real PFX
        assert not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", value), name
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", pf["runTokenKeyExpiry"]["value"])


def test_postgres_has_two_entra_admins_and_stays_entra_only(arm):
    d, pg = _module(arm, "postgres")
    admins = d["properties"]["parameters"]["administrators"]["value"]
    assert len(admins) == 2
    assert [a["principalType"] for a in admins] == [
        "[parameters('postgresAdminType')]",
        "ServicePrincipal",
    ]
    assert "bootstrap" in admins[1]["objectId"] and "principalId" in admins[1]["objectId"]
    (res,) = resources(pg, "Microsoft.DBforPostgreSQL/flexibleServers/administrators")
    assert res["copy"]["count"] == "[length(parameters('administrators'))]"
    (server,) = resources(pg, "Microsoft.DBforPostgreSQL/flexibleServers")
    auth = server["properties"]["authConfig"]
    assert auth["passwordAuth"] == "Disabled" and auth["activeDirectoryAuth"] == "Enabled"
    cfgs = resources(pg, "Microsoft.DBforPostgreSQL/flexibleServers/configurations")
    cfg = {c["name"].split("'")[-2]: c["properties"] for c in cfgs}
    assert cfg == {"require_secure_transport": {"value": "on", "source": "user-override"}}
    assert not [c for c in cfgs if "azure.extensions" in c["name"]]


# --- Task 14: Container Apps environment, apps and jobs -------------------------------------

APP_IDENTITIES = ["web", "api", "worker", "mcp-ledger", "mcp-vendor", "mcp-docs"]
JOB_IDENTITIES = {"bootstrap": "bootstrap", "pilot-load": "loader"}
IMAGE_RE = re.compile(r"^ghcr\.io/godson90/data-analyst-[a-z-]+@sha256:[0-9a-f]{64}$")
ID_REF = re.compile(r"parameters\('identities'\)(?:\.(\w+)|\['([\w-]+)'\])")


def _apps_template(arm):
    return _module(arm, "apps")[1]


def _named(arm, type_, short):
    prefix = "caj" if type_ == "Microsoft.App/jobs" else "ca"
    want = f"{prefix}-{{0}}-{short}"
    (one,) = [r for r in resources(_apps_template(arm), type_) if r["name"].split("'")[1] == want]
    return one


def _identity_key(res):
    keys = list(res["identity"]["userAssignedIdentities"])
    assert len(keys) == 1 and res["identity"]["type"] == "UserAssigned"
    (m,) = ID_REF.findall(keys[0])
    return m[0] or m[1]


def _env(res):
    (c,) = res["properties"]["template"]["containers"]
    return c["env"]


def _env_names(arm, res):
    """Every env var name of the app, including names produced by a concat or a loop."""
    template = _apps_template(arm)
    text = json.dumps(_env(res))
    for var in re.findall(r"variables\('(\w+)'\)", text):
        text += json.dumps(template["variables"][var])
    return set(re.findall(r'"name": "([A-Za-z0-9_]+)"', text)) | set(
        re.findall(r"format\('([A-Z_]+)_\{0\}'", text)
    )


def _env_value(res, name):
    (e,) = [e for e in _env(res) if e["name"] == name]
    return e.get("value", e.get("secretRef"))


def _all_apps(arm):
    return {s: _named(arm, "Microsoft.App/containerApps", s) for s in APP_IDENTITIES}


def _all_jobs(arm):
    return {s: _named(arm, "Microsoft.App/jobs", s) for s in JOB_IDENTITIES}


def test_environment_is_internal_with_peer_encryption_and_consumption_only(arm):
    (env,) = resources(_apps_template(arm), "Microsoft.App/managedEnvironments")
    p = env["properties"]
    assert p["vnetConfiguration"]["internal"] is True
    assert p["vnetConfiguration"]["infrastructureSubnetId"] == "[parameters('acaSubnetId')]"
    assert p["peerTrafficConfiguration"]["encryption"]["enabled"] is True
    assert p["appLogsConfiguration"]["destination"] == "azure-monitor"
    assert [w["workloadProfileType"] for w in p["workloadProfiles"]] == ["Consumption"]
    diag = [
        d
        for d in resources(_apps_template(arm), "Microsoft.Insights/diagnosticSettings")
        if "managedEnvironments" in d.get("scope", "")
    ]
    assert len(diag) == 1
    dp = diag[0]["properties"]
    assert dp["workspaceId"] == "[parameters('workspaceId')]"
    assert dp["logAnalyticsDestinationType"] == "Dedicated"
    assert {x["category"] for x in dp["logs"]} >= {
        "ContainerAppConsoleLogs",
        "ContainerAppSystemLogs",
    }


def test_private_dns_zone_for_the_environment_domain_is_linked_to_hub_and_spoke(arm):
    d, dns = _module(arm, "apps-dns")
    (zone,) = resources(dns, "Microsoft.Network/privateDnsZones")
    assert zone["name"] == "[parameters('zoneName')]"
    assert d["properties"]["parameters"]["zoneName"]["value"].endswith(".defaultDomain]")
    records = resources(dns, "Microsoft.Network/privateDnsZones/A")
    assert sorted(r["name"].split("'")[-2] for r in records) == ["*", "@"]
    for r in records:
        assert r["properties"]["aRecords"] == [{"ipv4Address": "[parameters('staticIp')]"}]
    links = resources(dns, "Microsoft.Network/privateDnsZones/virtualNetworkLinks")
    assert len(links) == 2
    assert {x["properties"]["virtualNetwork"]["id"] for x in links} == {
        "[parameters('hubVnetId')]",
        "[parameters('spokeVnetId')]",
    }


def test_only_web_has_external_ingress_and_ports_match_the_images(arm):
    ports = {"web": 3000, "api": 8000, "mcp-ledger": 8080, "mcp-vendor": 8080, "mcp-docs": 8080}
    apps = _all_apps(arm)
    for short, app in apps.items():
        ingress = app["properties"]["configuration"].get("ingress")
        if short == "worker":
            assert not ingress, "the worker has no ingress"
            continue
        assert ingress["external"] is (short == "web"), short
        assert ingress["targetPort"] == ports[short], short
        assert ingress["transport"] == "auto" or ingress["transport"] == "http"
        assert ingress.get("allowInsecure", False) is False


def test_probes_only_where_there_is_ingress(arm):
    for short, app in _all_apps(arm).items():
        (c,) = app["properties"]["template"]["containers"]
        kinds = {p["type"]: p for p in c.get("probes", [])}
        if short == "worker":
            assert not kinds
            continue
        assert set(kinds) == {"Liveness", "Readiness"}, short
        for p in kinds.values():
            assert p["httpGet"]["path"] == "/healthz", short
    for job in _all_jobs(arm).values():
        (c,) = job["properties"]["template"]["containers"]
        assert not c.get("probes")


def test_apps_run_one_replica_minimum_with_the_consumption_profile(arm):
    for short, app in _all_apps(arm).items():
        assert app["properties"]["template"]["scale"]["minReplicas"] == 1, short
        assert app["properties"]["workloadProfileName"] == "Consumption", short


def test_every_app_and_job_has_its_own_identity(arm):
    keys = {s: _identity_key(a) for s, a in _all_apps(arm).items()}
    assert keys == {s: s for s in APP_IDENTITIES}
    jkeys = {s: _identity_key(j) for s, j in _all_jobs(arm).items()}
    assert jkeys == JOB_IDENTITIES
    assert len(set(keys.values()) | set(jkeys.values())) == 8
    for short, app in {**_all_apps(arm), **_all_jobs(arm)}.items():
        ident = keys.get(short) or jkeys[short]
        cid = _env_value(app, "AZURE_CLIENT_ID")
        assert re.search(rf"parameters\('identities'\)(\.{ident}|\['{ident}'\])\.clientId", cid)


def test_every_app_sets_the_common_pilot_environment(arm):
    for short, app in {**_all_apps(arm), **_all_jobs(arm)}.items():
        names = _env_names(arm, app)
        assert _env_value(app, "APP_ENV") == "pilot", short
        assert "AZURE_CLIENT_ID" in names, short
        if short == "web":
            continue
        assert _env_value(app, "DATABASE_ENTRA_AUTH") == "1", short
        var = "MCP_DATABASE_URL" if short.startswith("mcp-") else "DATABASE_URL"
        url = _env_value(app, var)
        assert "postgresql://" in url and "/audit?sslmode=require" in url, short
        assert "parameters('postgresHost')" in url, short
        assert "password" not in url.lower(), short


def test_no_dev_variable_and_no_local_signing_key_anywhere(arm):
    for short, app in {**_all_apps(arm), **_all_jobs(arm)}.items():
        names = _env_names(arm, app)
        assert not [n for n in names if n.startswith("DEV_")], short
        assert "MCP_RUN_TOKEN_SIGNING_KEY" not in names, short


def test_worker_environment_uses_http_tools_key_vault_signing_and_foundry_entra(arm):
    w = _all_apps(arm)["worker"]
    names = _env_names(arm, w)
    assert _env_value(w, "AGENT_TOOLS") == "http"
    assert _env_value(w, "MODEL_PROVIDER") == "foundry"
    assert _env_value(w, "FOUNDRY_AUTH") == "entra"
    assert "ANTHROPIC_FOUNDRY_API_KEY" not in names
    assert "parameters('foundryResourceEndpoint')" in _env_value(w, "ANTHROPIC_FOUNDRY_BASE_URL")
    for role in ("triage", "invoice_document", "vendor", "critic", "workpaper", "judge"):
        assert (
            _env_value(w, f"FOUNDRY_DEPLOYMENT_{role.upper()}")
            == f"[parameters('foundryDeployments').{role}]"
        )
    assert "MCP_RUN_TOKEN_KEY_VAULT_KEY" not in names
    assert (
        _env_value(w, "MCP_RUN_TOKEN_KEY_VAULT_KEY_ID")
        == "[parameters('runTokenKeyIdWithVersion')]"
    )
    for tool, short in (("LEDGER", "mcp-ledger"), ("VENDOR", "mcp-vendor"), ("DOCS", "mcp-docs")):
        url = _env_value(w, f"MCP_{tool}_URL")
        assert f"-{short}.internal.{{1}}/mcp'" in url, url
        assert "defaultDomain" in url, url


def test_tool_servers_verify_with_the_key_vault_public_key_and_bind_all_interfaces(arm):
    for short in ("mcp-ledger", "mcp-vendor", "mcp-docs"):
        app = _all_apps(arm)[short]
        names = _env_names(arm, app)
        assert _env_value(app, "MCP_RUN_TOKEN_KEY_VAULT_KEY") == "[parameters('runTokenKeyUrl')]"
        assert _env_value(app, "MCP_BIND_HOST") == "0.0.0.0"
        assert "MCP_RUN_TOKEN_KEY_VAULT_KEY_ID" not in names
        assert "DATABASE_URL" not in names


def test_api_and_web_settings(arm):
    api = _all_apps(arm)["api"]
    for n in ("ENTRA_TENANT_ID", "ENTRA_API_AUDIENCE", "USER_DIRECTORY_JSON"):
        assert n in _env_names(arm, api)
    assert _env_value(api, "WEB_ORIGIN") == "[format('https://{0}', parameters('publicHostName'))]"
    web = _all_apps(arm)["web"]
    assert _env_value(web, "AUTH_URL") == "[format('https://{0}', parameters('publicHostName'))]"
    assert _env_value(web, "AUTH_TRUST_HOST") == "true"
    assert ".internal." in _env_value(web, "API_BASE_URL")
    for n in (
        "AUTH_MICROSOFT_ENTRA_ID_ID",
        "AUTH_MICROSOFT_ENTRA_ID_ISSUER",
        "ENTRA_API_SCOPE",
        "AUTH_SECRET",
        "AUTH_MICROSOFT_ENTRA_ID_SECRET",
    ):
        assert n in _env_names(arm, web), n


def test_web_secrets_are_key_vault_references_with_the_web_identity(arm):
    web = _all_apps(arm)["web"]
    secrets = {s["name"]: s for s in web["properties"]["configuration"]["secrets"]}
    assert set(secrets) == {"auth-secret", "entra-web-client-secret"}
    for s in secrets.values():
        assert set(s) == {"name", "keyVaultUrl", "identity"}, "no inline secret value"
        assert "parameters('identities').web.id" in s["identity"]
        assert "parameters('keyVaultUri')" in s["keyVaultUrl"]
    assert _env_value(web, "AUTH_SECRET") == "auth-secret"
    assert _env_value(web, "AUTH_MICROSOFT_ENTRA_ID_SECRET") == "entra-web-client-secret"
    for short, app in {**_all_apps(arm), **_all_jobs(arm)}.items():
        if short != "web":
            assert not app["properties"]["configuration"].get("secrets"), short


def test_images_are_deployed_by_digest_from_the_images_parameter(arm):
    target = {s: s for s in APP_IDENTITIES} | {"bootstrap": "jobs", "pilot-load": "jobs"}
    for short, res in {**_all_apps(arm), **_all_jobs(arm)}.items():
        (c,) = res["properties"]["template"]["containers"]
        t = target[short]
        assert c["image"] in (f"[parameters('images').{t}]", f"[parameters('images')['{t}']]"), (
            short
        )
        assert "registries" not in res["properties"]["configuration"], "public GHCR: no credentials"
    pilot = json.loads((ROOT / "infra" / "main.parameters.pilot.json").read_text())["parameters"]
    images = pilot["images"]["value"]
    assert set(images) == {"api", "worker", "mcp-ledger", "mcp-vendor", "mcp-docs", "jobs", "web"}
    for name, ref in images.items():
        assert IMAGE_RE.match(ref), (name, ref)
        assert f"data-analyst-{name}@" in ref


def test_one_verify_interval_feeds_alerts_and_every_app_that_reads_it(arm):
    top = {r["name"]: r for r in resources(arm, "Microsoft.Resources/deployments")}
    for module in ("alerts", "apps"):
        got = top[module]["properties"]["parameters"]["verifyIntervalSeconds"]["value"]
        assert got == "[parameters('verifyIntervalSeconds')]", module
    apps = _all_apps(arm)
    for short in ("api", "worker"):
        assert (
            _env_value(apps[short], "AUDIT_FULL_VERIFY_SECONDS")
            == "[string(parameters('verifyIntervalSeconds'))]"
        )


def test_jobs_are_manual_one_shot_and_run_the_expected_commands(arm):
    jobs = _all_jobs(arm)
    for job in jobs.values():
        p = job["properties"]["configuration"]
        assert p["triggerType"] == "Manual"
        assert p["replicaTimeout"] == 1800 and p["replicaRetryLimit"] == 0
    (bc,) = jobs["bootstrap"]["properties"]["template"]["containers"]
    assert bc["command"] == ["python", "-m", "scripts.bootstrap_db"]
    assert bc["args"][0] == "--url" and bc["args"][2] == "--principals"
    assert "variables('principals')" in bc["args"][3]
    (lc,) = jobs["pilot-load"]["properties"]["template"]["containers"]
    assert lc["command"] == ["python", "-m", "scripts.pilot_load"]
    assert lc["args"][:2] == ["--url", lc["args"][1]]
    assert "USER_DIRECTORY_JSON" in lc["args"] and "--workdir" in lc["args"]
    assert (
        _env_value(jobs["pilot-load"], "USER_DIRECTORY_JSON") == "[parameters('userDirectoryJson')]"
    )


def test_bootstrap_principals_map_six_logins_to_their_groups(arm):
    principals = _apps_template(arm)["variables"]["principals"]
    got = {}
    for p in principals:
        (m,) = ID_REF.findall(p["login"])
        key = m[0] or m[1]
        assert p["login"].endswith(".name]"), p
        assert p["object_id"].endswith(f"{key}.principalId]") or p["object_id"].endswith(
            f"{key}'].principalId]"
        ), p
        got[key] = p["member_of"]
    assert got == {
        "api": "app_runtime",
        "worker": "app_runtime",
        "loader": "app_runtime",
        "mcp-ledger": "mcp_reader",
        "mcp-vendor": "mcp_reader",
        "mcp-docs": "mcp_reader",
    }
    assert len(principals) == 6


def test_writable_scratch_paths_are_empty_dir_volumes(arm):
    web = _all_apps(arm)["web"]["properties"]["template"]
    (vol,) = web["volumes"]
    assert vol["storageType"] == "EmptyDir"
    (mount,) = web["containers"][0]["volumeMounts"]
    assert mount["mountPath"] == "/app/.next/cache" and mount["volumeName"] == vol["name"]
    load = _all_jobs(arm)["pilot-load"]["properties"]["template"]
    assert load["volumes"][0]["storageType"] == "EmptyDir"
    assert load["containers"][0]["volumeMounts"][0]["mountPath"] == "/work"


def test_apps_module_outputs_and_main_wiring(arm):
    _, apps = _module(arm, "apps")
    assert set(apps["outputs"]) == {"environmentStaticIp", "defaultDomain", "webFqdn"}
    assert {"environmentStaticIp", "defaultDomain", "webFqdn"} <= set(arm["outputs"])
    top = {r["name"]: r for r in resources(arm, "Microsoft.Resources/deployments")}
    p = top["apps"]["properties"]["parameters"]
    assert p["runTokenKeyIdWithVersion"]["value"].startswith("[reference('secrets')")
    assert p["runTokenKeyUrl"]["value"].startswith("[reference('secrets')")
    assert p["postgresHost"]["value"].startswith("[reference('postgres')")
    assert p["acaSubnetId"]["value"].startswith("[reference('network')")
    assert p["identities"]["value"].startswith("[reference('identities')")


def test_new_parameters_are_required_and_covered_by_the_psrule_file(arm):
    required = {
        "images",
        "entraTenantId",
        "entraApiAudience",
        "entraApiScope",
        "entraWebClientId",
        "publicHostName",
        "userDirectoryJson",
        "foundryResourceEndpoint",
        "foundryDeployments",
        "runTokenReaderRoleId",
    }
    for name in required:
        assert "defaultValue" not in arm["parameters"][name], name
    pf = json.loads((ROOT / "infra" / "main.psrule.parameters.json").read_text())["parameters"]
    assert required <= set(pf)
    assert all(
        str(v["value"]).startswith("psrule-fake-") or isinstance(v["value"], (dict, str))
        for k, v in pf.items()
        if k in required
    )


def _appgw(arm):
    _, t = _module(arm, "appgw")
    (gw,) = resources(t, "Microsoft.Network/applicationGateways")
    (waf,) = resources(t, "Microsoft.Network/ApplicationGatewayWebApplicationFirewallPolicies")
    return t, gw["properties"], waf["properties"]


def test_appgw_is_waf_v2_in_prevention_with_drs_21_and_bot_manager(arm):
    _, gw, waf = _appgw(arm)
    assert gw["sku"] == {"name": "WAF_v2", "tier": "WAF_v2"}
    assert gw["autoscaleConfiguration"] == {"minCapacity": 1, "maxCapacity": 2}
    assert gw["firewallPolicy"]["id"]
    assert waf["policySettings"]["mode"] == "Prevention"
    assert waf["policySettings"]["state"] == "Enabled"
    assert waf["policySettings"]["requestBodyCheck"] is True
    assert waf["policySettings"]["maxRequestBodySizeInKb"] == 128
    assert waf["policySettings"]["fileUploadLimitInMb"] == 1
    sets = {(s["ruleSetType"], s["ruleSetVersion"]) for s in waf["managedRules"]["managedRuleSets"]}
    assert sets == {("Microsoft_DefaultRuleSet", "2.1"), ("Microsoft_BotManagerRuleSet", "1.1")}


def test_appgw_listeners_redirect_http_and_terminate_tls_with_the_key_vault_cert(arm):
    _, gw, _ = _appgw(arm)
    assert gw["sslPolicy"] == {"policyType": "Predefined", "policyName": "AppGwSslPolicy20220101S"}
    (cert,) = gw["sslCertificates"]
    assert cert["properties"]["keyVaultSecretId"] == "[parameters('tlsCertSecretUri')]"
    listeners = {x["name"]: x["properties"] for x in gw["httpListeners"]}
    https = next(v for v in listeners.values() if v["protocol"] == "Https")
    http = next(v for v in listeners.values() if v["protocol"] == "Http")
    assert "frontendPorts/port-443" in https["frontendPort"]["id"]
    assert "frontendPorts/port-80" in http["frontendPort"]["id"]
    assert https["hostName"] == "[parameters('publicHostName')]"
    assert https["sslCertificate"]["id"]
    assert "sslCertificate" not in http
    rules = {r["name"]: r["properties"] for r in gw["requestRoutingRules"]}
    http_name = next(n for n, v in listeners.items() if v is http)
    http_rules = [
        r
        for r in rules.values()
        if r["httpListener"]["id"].startswith(f"[format('{{0}}httpListeners/{http_name}'")
    ]
    assert len(http_rules) == 1
    (rule,) = http_rules
    assert rule["ruleType"] == "Basic" and rule["redirectConfiguration"]
    assert "backendAddressPool" not in rule and "backendHttpSettings" not in rule
    (redirect,) = gw["redirectConfigurations"]
    assert redirect["properties"]["redirectType"] == "Permanent"
    assert redirect["properties"]["includePath"] is True
    assert redirect["properties"]["includeQueryString"] is True
    assert all("priority" in r for r in rules.values())
    assert len({r["priority"] for r in rules.values()}) == len(rules)


def test_appgw_backend_is_https_to_the_web_fqdn_with_a_healthz_probe(arm):
    _, gw, _ = _appgw(arm)
    (pool,) = gw["backendAddressPools"]
    assert pool["properties"]["backendAddresses"] == [{"fqdn": "[parameters('backendFqdn')]"}]
    (settings,) = gw["backendHttpSettingsCollection"]
    sp = settings["properties"]
    assert sp["protocol"] == "Https" and sp["port"] == 443
    assert sp["pickHostNameFromBackendAddress"] is True
    assert sp["probe"]["id"]
    (probe,) = gw["probes"]
    pp = probe["properties"]
    assert pp["protocol"] == "Https" and pp["path"] == "/healthz"
    assert pp["pickHostNameFromBackendHttpSettings"] is True
    assert pp["match"]["statusCodes"] == ["200"]


def test_appgw_sets_x_forwarded_host_on_the_https_route(arm):
    _, gw, _ = _appgw(arm)
    (rs,) = gw["rewriteRuleSets"]
    (rule,) = rs["properties"]["rewriteRules"]
    (hdr,) = rule["actionSet"]["requestHeaderConfigurations"]
    assert hdr == {
        "headerName": "X-Forwarded-Host",
        "headerValue": "[parameters('publicHostName')]",
    }
    routed = [r for r in gw["requestRoutingRules"] if "rewriteRuleSet" in r["properties"]]
    assert len(routed) == 1 and routed[0]["properties"]["backendAddressPool"]


def test_appgw_uses_the_appgw_identity_and_logs_to_the_workspace(arm):
    t, _, _ = _appgw(arm)
    (gw,) = resources(t, "Microsoft.Network/applicationGateways")
    assert list(gw["identity"]["userAssignedIdentities"]) == [
        "[format('{0}', parameters('identityId'))]"
    ]
    assert gw["identity"]["type"] == "UserAssigned"
    (diag,) = resources(t, "Microsoft.Insights/diagnosticSettings")
    assert diag["properties"]["workspaceId"] == "[parameters('workspaceId')]"
    cats = {x["category"] for x in diag["properties"]["logs"] if x.get("enabled")}
    assert {"ApplicationGatewayAccessLog", "ApplicationGatewayFirewallLog"} <= cats
    (pip,) = resources(t, "Microsoft.Network/publicIPAddresses")
    assert pip["properties"]["dnsSettings"]["domainNameLabel"] == "[parameters('dnsLabel')]"


def test_exactly_three_standard_static_public_ips_each_owned_by_its_consumer(arm):
    owners = {}
    for d in resources(arm, "Microsoft.Resources/deployments"):
        inner = d["properties"]["template"]
        pips = resources(inner, "Microsoft.Network/publicIPAddresses")
        if pips:
            owners[d["name"]] = pips
    assert {k: len(v) for k, v in owners.items()} == {"firewall": 2, "appgw": 1}
    total = [p for v in owners.values() for p in v]
    assert len(total) == 3
    for p in total:
        assert p["sku"]["name"] == "Standard"
        assert p["properties"]["publicIPAllocationMethod"] == "Static"
    # Only the gateway references its IP from a frontend configuration.
    _, gw, _ = _appgw(arm)
    (fe,) = gw["frontendIPConfigurations"]
    assert "publicIPAddress" in fe["properties"] and "subnet" not in fe["properties"]
    assert len(resources(arm, "Microsoft.Network/publicIPAddresses")) == 3


def test_appgw_wiring_in_main(arm):
    top = {r["name"]: r for r in resources(arm, "Microsoft.Resources/deployments")}
    p = top["appgw"]["properties"]["parameters"]
    assert p["subnetId"]["value"].startswith("[reference('hub')")
    assert p["identityId"]["value"].startswith("[reference('identities')")
    assert p["tlsCertSecretUri"]["value"].startswith("[reference('secrets')")
    assert p["backendFqdn"]["value"].startswith("[reference('apps')")
    assert p["workspaceId"]["value"].startswith("[reference('monitor')")
    assert p["publicHostName"]["value"] == "[parameters('publicHostName')]"
    assert p["dnsLabel"]["value"] == "[parameters('dnsLabel')]"
    assert "defaultValue" not in arm["parameters"]["dnsLabel"]
    pf = json.loads((ROOT / "infra" / "main.psrule.parameters.json").read_text())["parameters"]
    assert "dnsLabel" in pf
    assert {"appGwPublicIp", "appGwFqdn"} <= set(arm["outputs"])
    assert "'/versions/" not in secrets_output(arm)


def secrets_output(arm) -> str:
    _, s = _module(arm, "secrets")
    return json.dumps(s["outputs"]["tlsCertSecretId"])


def test_internal_ingress_accepts_only_the_aca_subnet(arm):
    template = _apps_template(arm)
    (rule,) = template["variables"]["subnetOnly"]
    assert rule["action"] == "Allow"
    assert rule["ipAddressRange"] == "[parameters('acaSubnetPrefix')]"
    for short, app in _all_apps(arm).items():
        ingress = app["properties"]["configuration"].get("ingress")
        if short in ("web", "worker"):
            assert not (ingress or {}).get("ipSecurityRestrictions"), short
            continue
        assert ingress["ipSecurityRestrictions"] == "[variables('subnetOnly')]", short


def test_pilot_load_job_is_safe_to_start_twice(arm):
    (lc,) = _all_jobs(arm)["pilot-load"]["properties"]["template"]["containers"]
    assert "--if-empty" in lc["args"] and "--replace" not in lc["args"]
