// VNet with app/data/private-endpoint subnets, an NSG that blocks Internet inbound,
// and the Azure Government private DNS zones used by the private endpoints.
param location string
param tags object
param vnetName string
param nsgName string
param addressPrefix string = '10.20.0.0/16'

// Zone names derive from the cloud's suffixes (usgovcloudapi.net in Azure Government).
var keyVaultZone = 'privatelink${replace(environment().suffixes.keyvaultDns, 'vault', 'vaultcore')}'
var blobZone = 'privatelink.blob.${environment().suffixes.storage}'
var dfsZone = 'privatelink.dfs.${environment().suffixes.storage}'
var postgresZone = 'privatelink.postgres${environment().suffixes.sqlServerHostname}'
var zoneNames = [
  keyVaultZone
  blobZone
  dfsZone
  postgresZone
]

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: nsgName
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'deny-internet-inbound'
        properties: {
          priority: 4000
          direction: 'Inbound'
          access: 'Deny'
          protocol: '*'
          sourceAddressPrefix: 'Internet'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '*'
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: vnetName
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [addressPrefix]
    }
    subnets: [
      {
        name: 'snet-app'
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 24, 0)
          networkSecurityGroup: { id: nsg.id }
        }
      }
      {
        name: 'snet-data'
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 24, 1)
          networkSecurityGroup: { id: nsg.id }
        }
      }
      {
        name: 'snet-pe'
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 24, 2)
          networkSecurityGroup: { id: nsg.id }
          privateEndpointNetworkPolicies: 'Enabled'
        }
      }
    ]
  }
}

resource zones 'Microsoft.Network/privateDnsZones@2024-06-01' = [
  for z in zoneNames: {
    name: z
    location: 'global'
    tags: tags
  }
]

resource zoneLinks 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = [
  for (z, i) in zoneNames: {
    parent: zones[i]
    name: 'link-${vnetName}'
    location: 'global'
    tags: tags
    properties: {
      registrationEnabled: false
      virtualNetwork: { id: vnet.id }
    }
  }
]

output vnetId string = vnet.id
output appSubnetId string = '${vnet.id}/subnets/snet-app'
output dataSubnetId string = '${vnet.id}/subnets/snet-data'
output peSubnetId string = '${vnet.id}/subnets/snet-pe'
output keyVaultZoneId string = zones[0].id
output blobZoneId string = zones[1].id
output dfsZoneId string = zones[2].id
output postgresZoneId string = zones[3].id
