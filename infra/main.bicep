// Azure Government foundation scaffold (Phase 0). Validation only: nothing is deployed
// until ATO. Subscription-scope deployment is not used; deploy into an existing resource group.
targetScope = 'resourceGroup'

@allowed(['usgovvirginia', 'usgovarizona', 'usgovtexas'])
param location string

@allowed(['dev', 'test', 'prod'])
param env string

@minLength(3)
@maxLength(8)
param prefix string

@description('Audit container WORM retention in days. Confirm against the State records-retention schedule.')
param retentionDays int = 2555

var tags = {
  app: 'state-audit-analytics'
  env: env
  dataClassification: 'confidential'
}
var suffix = uniqueString(resourceGroup().id)
var base = '${prefix}-${env}'

module monitor 'modules/monitor.bicep' = {
  name: 'monitor'
  params: {
    location: location
    tags: tags
    name: 'log-${base}'
  }
}

module network 'modules/network.bicep' = {
  name: 'network'
  params: {
    location: location
    tags: tags
    vnetName: 'vnet-${base}'
    nsgName: 'nsg-${base}'
  }
}

module keyvault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    location: location
    tags: tags
    name: take('kv-${prefix}-${env}-${suffix}', 24)
    peSubnetId: network.outputs.peSubnetId
    privateDnsZoneId: network.outputs.keyVaultZoneId
    workspaceId: monitor.outputs.workspaceId
  }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  params: {
    location: location
    tags: tags
    name: take(toLower('st${prefix}${env}${suffix}'), 24)
    peSubnetId: network.outputs.peSubnetId
    blobZoneId: network.outputs.blobZoneId
    dfsZoneId: network.outputs.dfsZoneId
    workspaceId: monitor.outputs.workspaceId
    retentionDays: retentionDays
  }
}

output vnetId string = network.outputs.vnetId
output keyVaultId string = keyvault.outputs.keyVaultId
output storageAccountId string = storage.outputs.storageAccountId
output workspaceId string = monitor.outputs.workspaceId
