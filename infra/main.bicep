// Azure commercial pilot (hub-and-spoke), synthetic data only. Azure Government remains the
// production target: the usgov* regions stay allowed. Subscription-scope deployment is not used;
// deploy into an existing resource group.
targetScope = 'resourceGroup'

import { cmkConfig } from 'modules/postgres.bicep'

@allowed(['eastus', 'eastus2', 'centralus', 'usgovvirginia', 'usgovarizona', 'usgovtexas'])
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

@description('Postgres customer-managed key (all four fields required); null uses the service-managed key.')
param postgresCustomerManagedKey cmkConfig?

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

module hub 'modules/hub.bicep' = {
  name: 'hub'
  params: {
    location: location
    tags: tags
    name: 'vnet-${base}-hub'
  }
}

module network 'modules/network.bicep' = {
  name: 'network'
  params: {
    location: location
    tags: tags
    vnetName: 'vnet-${base}'
    nsgName: 'nsg-${base}'
    routeTableName: 'rt-${base}-spoke'
    // First usable address of AzureFirewallSubnet (10.10.0.0/26), which Azure assigns to the firewall.
    // Task 11 replaces this with the firewall module's output.
    firewallPrivateIp: '10.10.0.4'
    hubVnetId: hub.outputs.vnetId
    hubVnetName: hub.outputs.vnetName
    zoneNames: hub.outputs.zoneNames
  }
}

module keyvault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    location: location
    tags: tags
    name: take('kv-${prefix}-${env}-${suffix}', 24)
    peSubnetId: network.outputs.peSubnetId
    privateDnsZoneId: hub.outputs.keyVaultZoneId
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
    blobZoneId: hub.outputs.blobZoneId
    dfsZoneId: hub.outputs.dfsZoneId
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
    privateDnsZoneId: hub.outputs.postgresZoneId
    workspaceId: monitor.outputs.workspaceId
    skuName: postgresSkuName
    storageSizeGB: postgresStorageGB
    adminObjectId: postgresAdminObjectId
    adminName: postgresAdminName
    adminType: postgresAdminType
    customerManagedKey: postgresCustomerManagedKey
  }
}

output vnetId string = network.outputs.vnetId
output hubVnetId string = hub.outputs.vnetId
output keyVaultId string = keyvault.outputs.keyVaultId
output storageAccountId string = storage.outputs.storageAccountId
output workspaceId string = monitor.outputs.workspaceId
output postgresServerId string = postgres.outputs.serverId
