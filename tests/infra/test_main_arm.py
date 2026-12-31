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
    if role.startswith("[subscriptionResourceId("):
        var = re.search(r"variables\('(\w+)'\)", role)[1]
        role = variables[var]  # the compiled GUID, checked against the expected built-in roles
    else:
        assert role.startswith("[resourceId('Microsoft.Authorization/roleDefinitions', guid("), role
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


def test_public_key_reader_role_is_one_data_action(arm):
    sec, _ = _assignments(arm)
    (role,) = resources(sec, "Microsoft.Authorization/roleDefinitions")
    (perm,) = role["properties"]["permissions"]
    assert perm["actions"] == []
    assert perm["dataActions"] == ["Microsoft.KeyVault/vaults/keys/read"]
    assert not perm.get("notActions") and not perm.get("notDataActions")
    assert role["properties"]["assignableScopes"] == ["[resourceGroup().id]"]
    assert role["name"].startswith("[guid(")
    assert sec["variables"]["mcpServices"] == ["mcp-ledger", "mcp-vendor", "mcp-docs"]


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
