// Azure Firewall Basic in the hub. Spoke egress (snet-aca, via the UDR) is allowed only to the
// FQDNs below over HTTPS; there are no network rules. Basic has no DNS proxy and no network FQDN
// rules. Key Vault, storage and Postgres are reached by private endpoint, so they need no rule.
param location string
param tags object
param name string
param firewallSubnetId string
param mgmtSubnetId string
param workspaceId string
@description('Foundry model endpoint host with no scheme, e.g. myfoundry.services.ai.azure.com.')
param foundryHost string
@description('Address prefix of the spoke VNet; the only allowed traffic source.')
param spokeAddressPrefix string

var egressFqdns = [
  foundryHost
  // Entra ID (public-cloud Entra hosts; the allow-list is fixed by the pilot's design)
  #disable-next-line no-hardcoded-env-urls
  'login.microsoftonline.com'
  #disable-next-line no-hardcoded-env-urls
  '*.login.microsoftonline.com'
  '*.login.microsoft.com'
  'login.microsoft.com'
  '*.identity.azure.net'
  // Container images
  'ghcr.io'
  'pkg-containers.githubusercontent.com'
  'mcr.microsoft.com'
  '*.data.mcr.microsoft.com'
  // Container Apps platform
  'packages.aks.azure.com'
  'acs-mirror.azureedge.net'
]

resource pipData 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-${name}'
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource pipMgmt 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-${name}-mgmt'
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource policy 'Microsoft.Network/firewallPolicies@2024-05-01' = {
  name: 'fwp-${name}'
  location: location
  tags: tags
  properties: {
    sku: { tier: 'Basic' }
    // Alert is the only threat-intelligence mode Basic offers.
    threatIntelMode: 'Alert'
  }
}

resource rules 'Microsoft.Network/firewallPolicies/ruleCollectionGroups@2024-05-01' = {
  parent: policy
  name: 'egress'
  properties: {
    priority: 200
    ruleCollections: [
      {
        ruleCollectionType: 'FirewallPolicyFilterRuleCollection'
        name: 'allow-egress'
        priority: 210
        action: { type: 'Allow' }
        rules: [
          {
            ruleType: 'ApplicationRule'
            name: 'allow-https-fqdns'
            sourceAddresses: [spokeAddressPrefix]
            protocols: [{ protocolType: 'Https', port: 443 }]
            targetFqdns: egressFqdns
          }
        ]
      }
    ]
  }
}

resource firewall 'Microsoft.Network/azureFirewalls@2024-05-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    sku: { name: 'AZFW_VNet', tier: 'Basic' }
    firewallPolicy: { id: policy.id }
    ipConfigurations: [
      {
        name: 'ipconfig-data'
        properties: {
          subnet: { id: firewallSubnetId }
          publicIPAddress: { id: pipData.id }
        }
      }
    ]
    managementIpConfiguration: {
      name: 'ipconfig-mgmt'
      properties: {
        subnet: { id: mgmtSubnetId }
        publicIPAddress: { id: pipMgmt.id }
      }
    }
  }
  dependsOn: [rules]
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: firewall
  properties: {
    workspaceId: workspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'AZFWApplicationRule', enabled: true }
      { category: 'AZFWNetworkRule', enabled: true }
      { category: 'AZFWThreatIntel', enabled: true }
    ]
    metrics: [
      { category: 'AllMetrics', enabled: true }
    ]
  }
}

output privateIp string = firewall.properties.ipConfigurations[0].properties.privateIPAddress
output firewallName string = firewall.name
output publicIpName string = pipData.name
