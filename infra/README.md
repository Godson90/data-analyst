# Infrastructure (Azure commercial pilot)

Bicep for the audit analytics platform: a hub-and-spoke Azure commercial pilot, synthetic data only. Azure Government remains the production target (the usgov regions stay allowed).

**Nothing in this directory has been deployed.** Claude wrote and tested the templates (compiled, linted and checked by the tests in `tests/infra`) but never signed in to Azure or ran a deployment. The first deployment is yours, from `docs/runbooks/pilot-deploy.md`, after the branch is merged and CI has published the images.

## Layout

`main.bicep` is the entry point (resource-group scope). Its pilot parameters are `main.parameters.pilot.json`, committed as `REPLACE-` placeholders only: the filled values live in the `PILOT_PARAMETERS_B64` environment secret, the base64 of a git-ignored local file (never in git; see `docs/runbooks/pilot-deploy.md` step 4), and the plan job refuses to run while one placeholder remains in the rendered file. `main.parameters.json` is **dev only** (the older generic file, not used by the pilot workflow), and the digests in the `images` block are replaced by the workflow.

| Module | Purpose |
| --- | --- |
| `modules/hub.bicep` | Hub VNet `10.10.0.0/16` (`AzureFirewallSubnet`, `AzureFirewallManagementSubnet`, `snet-appgw`, `snet-ampls`), the NSGs for the gateway and link-scope subnets, and the eight shared private DNS zones (Key Vault, blob, dfs, postgres, four Azure Monitor), linked to the hub. No Bastion, no jump box. |
| `modules/firewall.bicep` | Azure Firewall Basic, policy with application rules only and a source filter of the spoke range, diagnostics. Allowed FQDNs: the Foundry host (derived from `foundryResourceEndpoint`), the Entra ID hosts, `ghcr.io`, `pkg-containers.githubusercontent.com`, `mcr.microsoft.com`, `*.data.mcr.microsoft.com`, `packages.aks.azure.com`, `acs-mirror.azureedge.net`. Nothing else. Basic has no DNS proxy and no network FQDN rules, so a change to the allow-list is a Bicep change (see "Allow-list drift" in `docs/threat-model.md`). |
| `modules/network.bicep` | Spoke VNet `10.20.0.0/16` (`snet-aca` delegated and routed `0.0.0.0/0` to the firewall by UDR `rt-saa-pilot-spoke`, `snet-data`, `snet-pe`), NSG denying Internet inbound, two-way peering with the hub, links to the hub's DNS zones. |
| `modules/identities.bicep` | One user-assigned managed identity per service (`web`, `api`, `worker`, `mcp-ledger`, `mcp-vendor`, `mcp-docs`) plus `bootstrap` (Postgres Entra administrator, runs migrations), `loader` (pilot load) and `appgw`. |
| `modules/keyvault.bicep` | RBAC-only Key Vault, purge protection, 90-day soft delete, public access disabled, private endpoint, AuditEvent diagnostics. |
| `modules/secrets.bicep` | Created through ARM so it works with the vault closed: the `run-token` key (EC P-256, 30-day expiry notice), the secrets `auth-secret`, `entra-web-client-secret` and `tls-cert`, every role assignment, each scoped to one key or secret: worker `Key Vault Crypto User` on the key, tool servers the custom `Run-token public key reader` on the key (a role the user creates beforehand from `roles/run-token-public-key-reader.json`, `keys/read` data action only; its GUID is the `runTokenReaderRoleId` parameter, and the deployment creates no role definition), web and Application Gateway `Key Vault Secrets User` on their own secrets. |
| `modules/storage.bicep` | ADLS Gen2 account (no public or shared-key access, TLS 1.2), `audit` container with unlocked time-based WORM retention (default 2555 days; confirm with the records-retention schedule), blob and dfs private endpoints, diagnostics. |
| `modules/postgres.bicep` | PostgreSQL Flexible Server 17: public access disabled, private endpoint, Entra-only authentication (the admin group and the bootstrap identity), geo-redundant backup, `audit` database, diagnostics, optional customer-managed key. |
| `modules/monitor.bicep` | Log Analytics workspace with public ingestion disabled and public query disabled by default (`monitorQueryAccess`), behind an Azure Monitor Private Link Scope with a private endpoint in the hub. |
| `modules/alerts.bicep` | Action group `ag-saa-pilot` (email `alertEmail`), two scheduled-query alerts (audit verification failed, audit verification stale), and the monthly budget `budget-saa-pilot` (1000, alerts at 80 and 100 percent actual and 100 percent forecast). |
| `modules/apps.bicep` | Internal Container Apps environment (Consumption profile only, peer-to-peer encryption, logs to Azure Monitor), the `web` app (the only app Application Gateway reaches), `api`, `worker` and three `mcp-*` apps with internal-only ingress, and the manual `bootstrap` and `pilot-load` jobs. One identity per app or job; images by `sha256` digest from the `images` parameter. `apps-dns.bicep` holds the private DNS zone for the environment domain. |
| `modules/appgw.bicep` | Application Gateway WAF_v2 (OWASP rule set, Prevention mode), the only public ingress: static public IP with `dnsLabel`, TLS termination with the `tls-cert` secret read by its own identity, a `/healthz` probe against the web app, diagnostics. |

Outputs include `appGwFqdn`, `appGwPublicIp`, `webFqdn`, `identities`, `signerIdWithVersion`, `runTokenKeyUrl` and `tlsCertSecretId`.

The immutability policy is intentionally not locked in IaC (locking is irreversible); lock it manually after approval.

## Cloud notes

- The Azure Monitor private DNS zones in `hub.bicep` (`privatelink.monitor.azure.com`, `privatelink.oms.opinsights.azure.com`, `privatelink.ods.opinsights.azure.com`, `privatelink.agentsvc.azure-automation.net`) are commercial-cloud names. Azure Government needs the `.us` variants. The firewall's Entra hosts are public-cloud hosts as well, so do not reuse the allow-list as is in Government.
- Region is `eastus`; if Firewall Basic is not offered there at deploy time, set `location` to `eastus2`.

## Validate

```
az bicep install
az bicep build --file infra/main.bicep --stdout > /dev/null
az bicep lint --file infra/main.bicep
```

## Pilot deploy

`.github/workflows/deploy.yml` (manual) verifies the published image digests and their attestations, runs `what-if` in the `pilot-plan` environment (no reviewers, read-only identity), then deploys in the `pilot` environment (required reviewers, the secrets, a separate identity) and runs the bootstrap job. The full user runbook, including the two identities, their roles, the GitHub setup, DNS, the Foundry role for the worker, the smoke checklist, certificate renewal and tear-down, is `docs/runbooks/pilot-deploy.md`. To save cost, run `scripts/azure/pilot-stop.sh RESOURCE_GROUP` and `pilot-start.sh RESOURCE_GROUP` (PowerShell 7 with `Az.Network` is needed; both accept `--dry-run`). Start the pilot load job manually per the runbook.
