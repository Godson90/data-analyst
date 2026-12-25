# Infrastructure (Azure Government)

Bicep scaffold for the audit analytics platform. Validation only: nothing is deployed until ATO.

| Module | Purpose |
| --- | --- |
| `main.bicep` | Entry point (resource-group scope). Params: `location` (usgov regions), `env`, `prefix`, `retentionDays`, `postgresAdminObjectId`/`postgresAdminName`/`postgresAdminType` (placeholders in `main.parameters.json`; replace before deploying), `postgresSkuName`, `postgresStorageGB`, `postgresCustomerManagedKey` (null, or an object with `keyId`, `identityId`, `geoBackupKeyId`, `geoBackupIdentityId`, all required). |
| `modules/network.bicep` | VNet (`snet-app`, `snet-data`, `snet-pe`), NSG denying Internet inbound, private DNS zones (`privatelink.vaultcore/blob/dfs/postgres.*.usgovcloudapi.net`) linked to the VNet. |
| `modules/keyvault.bicep` | RBAC-only Key Vault, purge protection, 90-day soft delete, public access disabled, private endpoint, AuditEvent diagnostics. |
| `modules/storage.bicep` | ADLS Gen2 account (no public/shared-key access, TLS 1.2), `audit` container with unlocked time-based WORM retention (default 2555 days; confirm with the records-retention schedule), blob + dfs private endpoints, diagnostics. |
| `modules/postgres.bicep` | PostgreSQL Flexible Server 17: public access disabled, private endpoint (`privatelink.postgres.database.usgovcloudapi.net`), Entra-only auth (password auth disabled; admin passed as object ID/name/type), geo-redundant backup, `audit` database, diagnostics, optional CMK (`customerManagedKey` object; all four fields required). SKU/storage default `Standard_D2ds_v5` / 128 GB. |
| `modules/monitor.bicep` | Log Analytics workspace receiving diagnostics. |

The immutability policy is intentionally not locked in IaC (locking is irreversible); lock it manually after approval.

## Validate

```
az bicep install
az bicep build --file infra/main.bicep --stdout > /dev/null
az bicep lint --file infra/main.bicep
```

Deployment is out of scope until ATO.
