# Infrastructure (Azure commercial pilot)

Bicep for the audit analytics platform: a hub-and-spoke Azure commercial pilot, synthetic data only. Azure Government remains the production target (the usgov regions stay allowed).

| Module | Purpose |
| --- | --- |
| `main.bicep` | Entry point (resource-group scope). Params: `location` (eastus, eastus2, centralus or the usgov regions), `env`, `prefix`, `retentionDays`, `postgresAdminObjectId`/`postgresAdminName`/`postgresAdminType` (placeholders in `main.parameters.json`; replace before deploying), `postgresSkuName`, `postgresStorageGB`, `postgresCustomerManagedKey` (null, or an object with `keyId`, `identityId`, `geoBackupKeyId`, `geoBackupIdentityId`, all required). |
| `modules/hub.bicep` | Hub VNet `10.10.0.0/16` (`AzureFirewallSubnet`, `AzureFirewallManagementSubnet`, `snet-appgw`, `snet-ampls`) and the eight shared private DNS zones (Key Vault, blob, dfs, postgres, four Azure Monitor), linked to the hub. |
| `modules/network.bicep` | Spoke VNet `10.20.0.0/16` (`snet-aca` delegated and routed `0.0.0.0/0` to the firewall, `snet-data`, `snet-pe`), NSG denying Internet inbound, two-way peering with the hub, links to the hub's DNS zones. |
| `modules/keyvault.bicep` | RBAC-only Key Vault, purge protection, 90-day soft delete, public access disabled, private endpoint, AuditEvent diagnostics. |
| `modules/storage.bicep` | ADLS Gen2 account (no public/shared-key access, TLS 1.2), `audit` container with unlocked time-based WORM retention (default 2555 days; confirm with the records-retention schedule), blob + dfs private endpoints, diagnostics. |
| `modules/postgres.bicep` | PostgreSQL Flexible Server 17: public access disabled, private endpoint (zone `privatelink.postgres.database.azure.com`, or `.usgovcloudapi.net` in Azure Government; owned by `hub.bicep`), Entra-only auth (password auth disabled; admin passed as object ID/name/type), geo-redundant backup, `audit` database, diagnostics, optional CMK (`customerManagedKey` object; all four fields required). SKU/storage default `Standard_D2ds_v5` / 128 GB. |
| `modules/monitor.bicep` | Log Analytics workspace receiving diagnostics. |
| `modules/apps.bicep` | Internal Container Apps environment (Consumption profile only, peer encryption, logs to Azure Monitor), the `web` (the only `external: true` ingress, still VNet-only), `api`, `worker` and three `mcp-*` apps, and the manual `bootstrap` and `pilot-load` jobs. One identity per app/job; images by digest from the `images` parameter (`main.parameters.pilot.json`). `apps-dns.bicep` holds the private DNS zone for the environment domain. |

The immutability policy is intentionally not locked in IaC (locking is irreversible); lock it manually after approval.

## Validate

```
az bicep install
az bicep build --file infra/main.bicep --stdout > /dev/null
az bicep lint --file infra/main.bicep
```

## Pilot deploy

`.github/workflows/deploy.yml` (manual) verifies the published image digests and their attestations, runs `what-if` in the `pilot-plan` environment (no reviewers), then deploys in the `pilot` environment (required reviewers) and runs the bootstrap job. Fill every `REPLACE-` value in `main.parameters.pilot.json` first; the plan job refuses otherwise. The Foundry firewall host is derived from `foundryResourceEndpoint`. To save cost, the user runs `scripts/azure/pilot-stop.sh RESOURCE_GROUP` and `pilot-start.sh RESOURCE_GROUP` (both accept `--dry-run`). Start the pilot load job manually per the runbook.
