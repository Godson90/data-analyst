// Hub VNet (firewall, firewall management, Application Gateway and AMPLS subnets) and the shared
// private DNS zones. The hub's zone links are created here; the spoke links the same zones.
param location string
param tags object
param name string
param addressPrefix string = '10.10.0.0/16'

// Zone names derive from the cloud's suffixes where one exists (usgovcloudapi.net in Azure Government).
// The Azure Monitor zones have no environment() suffix, so they use the public-cloud names.
var keyVaultZone = 'privatelink${replace(environment().suffixes.keyvaultDns, 'vault', 'vaultcore')}'
var blobZone = 'privatelink.blob.${environment().suffixes.storage}'
var dfsZone = 'privatelink.dfs.${environment().suffixes.storage}'
// Flexible-server private endpoints use privatelink.postgres.database.azure.com (not the
// sqlServerHostname suffix, which is database.windows.net in public cloud).
var postgresZone = environment().name == 'AzureUSGovernment'
  ? 'privatelink.postgres.database.usgovcloudapi.net'
  : 'privatelink.postgres.database.azure.com'
var zoneNames = [
  keyVaultZone
  blobZone
  dfsZone
  postgresZone
  'privatelink.monitor.azure.com'
  'privatelink.oms.opinsights.azure.com'
  'privatelink.ods.opinsights.azure.com'
  'privatelink.agentsvc.azure-automation.net'
]

// Application Gateway subnet. The firewall subnets cannot carry an NSG. The gateway's required inbound rules are below;
// everything else from the Internet is denied.
resource appGwNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-${name}-appgw'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        // Required by Application Gateway v2 for platform management traffic.
        name: 'allow-gatewaymanager-inbound'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: 'GatewayManager'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '65200-65535'
        }
      }
      {
        // Required by Application Gateway v2 for the platform load balancer's health probes.
        name: 'allow-azureloadbalancer-inbound'
        properties: {
          priority: 110
          direction: 'Inbound'
          access: 'Allow'
          protocol: '*'
          sourceAddressPrefix: 'AzureLoadBalancer'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '*'
        }
      }
      {
        // The only Internet allow in the deployment: the gateway's HTTPS listener (WAF-inspected).
        name: 'allow-internet-https-inbound'
        properties: {
          priority: 120
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: 'Internet'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '443'
        }
      }
      {
        // The HTTP listener only redirects to HTTPS.
        name: 'allow-internet-http-inbound'
        properties: {
          priority: 130
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: 'Internet'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '80'
        }
      }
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
      {
        // No remote-administration ports between machines in the virtual network.
        name: 'deny-lateral-traversal-outbound'
        properties: {
          priority: 4010
          direction: 'Outbound'
          access: 'Deny'
          protocol: '*'
          sourceAddressPrefix: '*'
          sourcePortRange: '*'
          destinationAddressPrefix: 'VirtualNetwork'
          destinationPortRanges: ['22', '3389', '5985', '5986']
        }
      }
    ]
  }
}

// Private-endpoint (AMPLS) subnet.
resource amplsNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-${name}-ampls'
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
      {
        // No remote-administration ports between machines in the virtual network.
        name: 'deny-lateral-traversal-outbound'
        properties: {
          priority: 4010
          direction: 'Outbound'
          access: 'Deny'
          protocol: '*'
          sourceAddressPrefix: '*'
          sourcePortRange: '*'
          destinationAddressPrefix: 'VirtualNetwork'
          destinationPortRanges: ['22', '3389', '5985', '5986']
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [addressPrefix]
    }
    subnets: [
      {
        name: 'AzureFirewallSubnet'
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 26, 0)
        }
      }
      {
        name: 'AzureFirewallManagementSubnet'
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 26, 1)
        }
      }
      {
        name: 'snet-appgw'
        properties: {
          addressPrefix: cidrSubnet(addressPrefix, 24, 1)
          networkSecurityGroup: { id: appGwNsg.id }
        }
      }
      {
        name: 'snet-ampls'
        properties: {
          addressPrefix: cidrSubnet(cidrSubnet(addressPrefix, 24, 2), 27, 0)
          networkSecurityGroup: { id: amplsNsg.id }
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
    name: 'link-${name}'
    location: 'global'
    tags: tags
    properties: {
      registrationEnabled: false
      virtualNetwork: { id: vnet.id }
    }
  }
]

output vnetId string = vnet.id
output vnetName string = vnet.name
output firewallSubnetId string = '${vnet.id}/subnets/AzureFirewallSubnet'
output firewallMgmtSubnetId string = '${vnet.id}/subnets/AzureFirewallManagementSubnet'
output appGwSubnetId string = '${vnet.id}/subnets/snet-appgw'
output amplsSubnetId string = '${vnet.id}/subnets/snet-ampls'
@description('Names of every shared private DNS zone; the spoke links each one.')
output zoneNames array = zoneNames
output keyVaultZoneId string = zones[0].id
output blobZoneId string = zones[1].id
output dfsZoneId string = zones[2].id
output postgresZoneId string = zones[3].id
output monitorZoneId string = zones[4].id
output omsZoneId string = zones[5].id
output odsZoneId string = zones[6].id
output agentSvcZoneId string = zones[7].id
