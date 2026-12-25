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

@description('Entra administrator for Postgres (object ID of a user, group or service principal). No passwords are used.')
param postgresAdminObjectId string

@description('Entra administrator display name.')
param postgresAdminName string

@allowed(['User', 'Group', 'ServicePrincipal'])
param postgresAdminType string = 'Group'

param postgresSkuName string = 'Standard_D2ds_v5'
param postgresStorageGB int = 128

@description('Key Vault key URI for Postgres CMK; empty uses the service-managed key.')
param postgresCmkKeyId string = ''

@description('User-assigned identity resource ID that can use the CMK key. Required with postgresCmkKeyId.')
param postgresCmkIdentityId string = ''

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

module postgres 'modules/postgres.bicep' = {
  name: 'postgres'
  params: {
    location: location
    tags: tags
    name: take('psql-${prefix}-${env}-${suffix}', 63)
    peSubnetId: network.outputs.peSubnetId
    privateDnsZoneId: network.outputs.postgresZoneId
    workspaceId: monitor.outputs.workspaceId
    skuName: postgresSkuName
    storageSizeGB: postgresStorageGB
    adminObjectId: postgresAdminObjectId
    adminName: postgresAdminName
    adminType: postgresAdminType
    customerManagedKeyId: postgresCmkKeyId
    customerManagedKeyIdentityId: postgresCmkIdentityId
  }
}

output vnetId string = network.outputs.vnetId
output keyVaultId string = keyvault.outputs.keyVaultId
output storageAccountId string = storage.outputs.storageAccountId
output workspaceId string = monitor.outputs.workspaceId
output postgresServerId string = postgres.outputs.serverId
