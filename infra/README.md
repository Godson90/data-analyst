# Infrastructure (Azure Government)

Bicep scaffold for the audit analytics platform. Validation only: nothing is deployed until ATO.

| Module | Purpose |
| --- | --- |
| `main.bicep` | Entry point (resource-group scope). Params: `location` (usgov regions), `env`, `prefix`, `retentionDays`. |
| `modules/network.bicep` | VNet (`snet-app`, `snet-data`, `snet-pe`), NSG denying Internet inbound, private DNS zones (`privatelink.vaultcore/blob/dfs.usgovcloudapi.net`) linked to the VNet. |
| `modules/keyvault.bicep` | RBAC-only Key Vault, purge protection, 90-day soft delete, public access disabled, private endpoint, AuditEvent diagnostics. |
| `modules/storage.bicep` | ADLS Gen2 account (no public/shared-key access, TLS 1.2), `audit` container with unlocked time-based WORM retention (default 2555 days; confirm with the records-retention schedule), blob + dfs private endpoints, diagnostics. |
| `modules/monitor.bicep` | Log Analytics workspace receiving diagnostics. |

The immutability policy is intentionally not locked in IaC (locking is irreversible); lock it manually after approval.

## Validate

```
az bicep install
az bicep build --file infra/main.bicep --stdout > /dev/null
az bicep lint --file infra/main.bicep
```

Deployment is out of scope until ATO.
