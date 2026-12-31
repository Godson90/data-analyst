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
