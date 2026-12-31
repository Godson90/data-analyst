// Azure Database for PostgreSQL Flexible Server: v17, no public network access, private endpoint,
// Entra-only authentication (no passwords), geo-redundant backup, diagnostics to Log Analytics,
// `audit` database, optional customer-managed key.
@export()
type cmkConfig = {
  @description('Key Vault key URI for the primary region.')
  keyId: string
  @description('Resource ID of the user-assigned identity with access to the primary key.')
  identityId: string
  @description('Key Vault key URI for geo-redundant backups.')
  geoBackupKeyId: string
  @description('Resource ID of the user-assigned identity with access to the geo backup key.')
  geoBackupIdentityId: string
}

type entraAdmin = {
  objectId: string
  name: string
  principalType: 'User' | 'Group' | 'ServicePrincipal'
}

param location string
param tags object
param name string
param peSubnetId string
param privateDnsZoneId string
param workspaceId string

@description('Compute SKU.')
param skuName string = 'Standard_D2ds_v5'

@description('Storage size in GB.')
param storageSizeGB int = 128

@minValue(7)
@maxValue(35)
param backupRetentionDays int = 35

@description('Entra administrators: objectId, display name (group name, UPN or service principal name) and principal type.')
param administrators entraAdmin[]

@description('Customer-managed key settings. Null keeps the service-managed key. All fields are required when set (geo-redundant backup needs its own key and identity).')
param customerManagedKey cmkConfig?

var cmk = customerManagedKey
resource server 'Microsoft.DBforPostgreSQL/flexibleServers@2025-08-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: skuName
    tier: 'GeneralPurpose'
  }
  identity: cmk != null
    ? {
        type: 'UserAssigned'
        userAssignedIdentities: union(
          { '${cmk!.identityId}': {} },
          { '${cmk!.geoBackupIdentityId}': {} }
        )
      }
    : null
  properties: {
    version: '17'
    createMode: 'Default'
    storage: {
      storageSizeGB: storageSizeGB
    }
    backup: {
      backupRetentionDays: backupRetentionDays
      geoRedundantBackup: 'Enabled'
    }
    authConfig: {
      activeDirectoryAuth: 'Enabled'
      passwordAuth: 'Disabled'
      tenantId: tenant().tenantId
    }
    network: {
      publicNetworkAccess: 'Disabled'
    }
    dataEncryption: cmk != null
      ? {
          type: 'AzureKeyVault'
          primaryKeyURI: cmk!.keyId
          primaryUserAssignedIdentityId: cmk!.identityId
          geoBackupKeyURI: cmk!.geoBackupKeyId
          geoBackupUserAssignedIdentityId: cmk!.geoBackupIdentityId
        }
      : null
  }
}

// Server-level operations are serialized, so administrators deploy one at a time.
@batchSize(1)
resource entraAdmins 'Microsoft.DBforPostgreSQL/flexibleServers/administrators@2025-08-01' = [
  for a in administrators: {
    parent: server
    name: a.objectId
    properties: {
      principalName: a.name
      principalType: a.principalType
      tenantId: tenant().tenantId
    }
  }
]

resource requireTls 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: server
  name: 'require_secure_transport'
  properties: {
    value: 'on'
    source: 'user-override'
  }
  dependsOn: [entraAdmins]
}

// Empty allow-list: no extension may be created by any role.
resource extensionAllowList 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: server
  name: 'azure.extensions'
  properties: {
    value: ''
    source: 'user-override'
  }
  dependsOn: [requireTls]
}

resource auditDb 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2025-08-01' = {
  parent: server
  name: 'audit'
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
  // Server-level operations are serialized; create the database after the administrators and configuration.
  dependsOn: [extensionAllowList]
}

resource pe 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'pe-${name}'
  location: location
  tags: tags
  properties: {
    subnet: { id: peSubnetId }
    privateLinkServiceConnections: [
      {
        name: 'postgres'
        properties: {
          privateLinkServiceId: server.id
          groupIds: ['postgresqlServer']
        }
      }
    ]
  }
}

resource peDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: pe
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      {
        name: 'postgres'
        properties: { privateDnsZoneId: privateDnsZoneId }
      }
    ]
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: server
  properties: {
    workspaceId: workspaceId
    logs: [
      {
        categoryGroup: 'allLogs'
        enabled: true
      }
    ]
    metrics: [
      {
        category: 'AllMetrics'
        enabled: true
      }
    ]
  }
}

output serverId string = server.id
output serverName string = server.name
output fqdn string = server.properties.fullyQualifiedDomainName
output databaseName string = auditDb.name
