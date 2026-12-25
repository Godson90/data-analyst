// Azure Database for PostgreSQL Flexible Server: v17, no public network access, private endpoint,
// Entra-only authentication (no passwords), geo-redundant backup, diagnostics to Log Analytics,
// `audit` database, optional customer-managed key.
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

@description('Entra administrator: object ID of the user, group or service principal.')
param adminObjectId string

@description('Entra administrator: display name (group name, user UPN or service principal name).')
param adminName string

@allowed(['User', 'Group', 'ServicePrincipal'])
param adminType string = 'Group'

@description('Key Vault key URI for a customer-managed key. Empty keeps the service-managed key.')
param customerManagedKeyId string = ''

@description('Resource ID of the user-assigned identity with access to the key. Required when customerManagedKeyId is set.')
param customerManagedKeyIdentityId string = ''

var useCmk = !empty(customerManagedKeyId)

resource server 'Microsoft.DBforPostgreSQL/flexibleServers@2025-08-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: skuName
    tier: 'GeneralPurpose'
  }
  identity: useCmk
    ? {
        type: 'UserAssigned'
        userAssignedIdentities: {
          '${customerManagedKeyIdentityId}': {}
        }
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
    dataEncryption: useCmk
      ? {
          type: 'AzureKeyVault'
          primaryKeyURI: customerManagedKeyId
          primaryUserAssignedIdentityId: customerManagedKeyIdentityId
        }
      : null
  }
}

resource entraAdmin 'Microsoft.DBforPostgreSQL/flexibleServers/administrators@2025-08-01' = {
  parent: server
  name: adminObjectId
  properties: {
    principalName: adminName
    principalType: adminType
    tenantId: tenant().tenantId
  }
}

resource auditDb 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2025-08-01' = {
  parent: server
  name: 'audit'
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
  // Server-level operations are serialized; create the database after the admin.
  dependsOn: [entraAdmin]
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
