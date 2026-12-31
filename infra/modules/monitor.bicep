// Log Analytics workspace behind an Azure Monitor Private Link Scope (AMPLS): sink for Key Vault,
// storage, Postgres, firewall and Container Apps diagnostics. Ingestion is private only; query is
// private only unless `queryAccess` is opened temporarily under a change record.
param location string
param tags object
param name string
@minValue(30)
@maxValue(730)
param retentionInDays int = 365

@description('Public query access to the workspace. Leave Disabled; open only temporarily under a change record.')
@allowed(['Disabled', 'Enabled'])
param queryAccess string = 'Disabled'

@description('Hub snet-ampls subnet ID that hosts the AMPLS private endpoint.')
param amplsSubnetId string
@description('Shared private DNS zone IDs for the AMPLS endpoint (the five zones the endpoint registers in).')
param monitorZoneId string
param omsZoneId string
param odsZoneId string
param agentSvcZoneId string
param blobZoneId string

resource workspace 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: retentionInDays
    publicNetworkAccessForIngestion: 'Disabled'
    publicNetworkAccessForQuery: queryAccess
    features: {
      disableLocalAuth: true
    }
  }
}

resource ampls 'Microsoft.Insights/privateLinkScopes@2021-07-01-preview' = {
  name: 'ampls-${name}'
  location: 'global'
  tags: tags
  properties: {
    accessModeSettings: {
      ingestionAccessMode: 'PrivateOnly'
      queryAccessMode: 'PrivateOnly'
    }
  }
}

resource scoped 'Microsoft.Insights/privateLinkScopes/scopedResources@2021-07-01-preview' = {
  parent: ampls
  name: 'scoped-${name}'
  properties: {
    linkedResourceId: workspace.id
  }
}

resource pe 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'pe-ampls-${name}'
  location: location
  tags: tags
  properties: {
    subnet: { id: amplsSubnetId }
    privateLinkServiceConnections: [
      {
        name: 'azuremonitor'
        properties: {
          privateLinkServiceId: ampls.id
          groupIds: ['azuremonitor']
        }
      }
    ]
  }
  dependsOn: [scoped]
}

resource peDns 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: pe
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      { name: 'monitor', properties: { privateDnsZoneId: monitorZoneId } }
      { name: 'oms', properties: { privateDnsZoneId: omsZoneId } }
      { name: 'ods', properties: { privateDnsZoneId: odsZoneId } }
      { name: 'agentsvc', properties: { privateDnsZoneId: agentSvcZoneId } }
      { name: 'blob', properties: { privateDnsZoneId: blobZoneId } }
    ]
  }
}

output workspaceId string = workspace.id
output workspaceName string = workspace.name
