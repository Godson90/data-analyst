"""Property tests over the compiled ARM of infra/main.bicep. Later infra tasks add assertions."""

import pytest

from .conftest import resources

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
        assert _public_access(r) == "Disabled", f"{r['name']} must have public network access Disabled"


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
            assert str(p.get("sourceAddressPrefix", "")).lower() not in {"internet", "*", "0.0.0.0/0"}, p
