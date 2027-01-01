// Application Gateway WAF_v2: the only public ingress. TLS terminates here with the user's
// certificate (read from Key Vault by the gateway's managed identity); the WAF runs in Prevention
// mode with the OWASP-based Default Rule Set 2.1 and Bot Manager 1.1. Plain HTTP only redirects.
param location string
param tags object
param name string
@description('The hub snet-appgw subnet (its NSG is created by the hub module).')
param subnetId string
@description('Resource id of the gateway user-assigned identity (Key Vault Secrets User on the certificate secret).')
param identityId string
@description('Unversioned Key Vault secret URI of the PFX, so certificate renewals are picked up.')
param tlsCertSecretUri string
@description('Public host name with no scheme; must match the certificate.')
param publicHostName string
@description('Internal FQDN of the web Container App (resolved through the private DNS zone linked to the hub).')
param backendFqdn string
param workspaceId string
@description('DNS label for the public IP; the user CNAMEs publicHostName to <label>.<region>.cloudapp.azure.com.')
param dnsLabel string

var gwId = resourceId('Microsoft.Network/applicationGateways', name)
var sub = '${gwId}/'

resource pip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-${name}'
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: {
    publicIPAllocationMethod: 'Static'
    dnsSettings: { domainNameLabel: dnsLabel }
  }
}

resource wafPolicy 'Microsoft.Network/ApplicationGatewayWebApplicationFirewallPolicies@2024-05-01' = {
  name: 'wafp-${name}'
  location: location
  tags: tags
  properties: {
    policySettings: {
      state: 'Enabled'
      mode: 'Prevention'
      requestBodyCheck: true
      maxRequestBodySizeInKb: 128
      fileUploadLimitInMb: 1
    }
    managedRules: {
      managedRuleSets: [
        { ruleSetType: 'Microsoft_DefaultRuleSet', ruleSetVersion: '2.1' }
        { ruleSetType: 'Microsoft_BotManagerRuleSet', ruleSetVersion: '1.1' }
      ]
    }
  }
}

resource gateway 'Microsoft.Network/applicationGateways@2024-05-01' = {
  name: name
  location: location
  tags: tags
  zones: ['1', '2', '3']
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identityId}': {} }
  }
  properties: {
    sku: { name: 'WAF_v2', tier: 'WAF_v2' }
    autoscaleConfiguration: { minCapacity: 1, maxCapacity: 2 }
    firewallPolicy: { id: wafPolicy.id }
    sslPolicy: { policyType: 'Predefined', policyName: 'AppGwSslPolicy20220101S' }
    gatewayIPConfigurations: [
      { name: 'gwip', properties: { subnet: { id: subnetId } } }
    ]
    frontendIPConfigurations: [
      { name: 'fe-public', properties: { publicIPAddress: { id: pip.id } } }
    ]
    frontendPorts: [
      { name: 'port-80', properties: { port: 80 } }
      { name: 'port-443', properties: { port: 443 } }
    ]
    sslCertificates: [
      { name: 'tls-cert', properties: { keyVaultSecretId: tlsCertSecretUri } }
    ]
    backendAddressPools: [
      { name: 'pool-web', properties: { backendAddresses: [{ fqdn: backendFqdn }] } }
    ]
    probes: [
      {
        name: 'probe-healthz'
        properties: {
          protocol: 'Https'
          path: '/healthz'
          interval: 30
          timeout: 30
          unhealthyThreshold: 3
          pickHostNameFromBackendHttpSettings: true
          match: { statusCodes: ['200'] }
        }
      }
    ]
    backendHttpSettingsCollection: [
      {
        name: 'bhs-web'
        properties: {
          protocol: 'Https'
          port: 443
          pickHostNameFromBackendAddress: true
          requestTimeout: 60
          cookieBasedAffinity: 'Disabled'
          probe: { id: '${sub}probes/probe-healthz' }
        }
      }
    ]
    httpListeners: [
      {
        name: 'lis-https'
        properties: {
          protocol: 'Https'
          hostName: publicHostName
          frontendIPConfiguration: { id: '${sub}frontendIPConfigurations/fe-public' }
          frontendPort: { id: '${sub}frontendPorts/port-443' }
          sslCertificate: { id: '${sub}sslCertificates/tls-cert' }
        }
      }
      {
        name: 'lis-http'
        properties: {
          protocol: 'Http'
          hostName: publicHostName
          frontendIPConfiguration: { id: '${sub}frontendIPConfigurations/fe-public' }
          frontendPort: { id: '${sub}frontendPorts/port-80' }
        }
      }
    ]
    redirectConfigurations: [
      {
        name: 'redirect-https'
        properties: {
          redirectType: 'Permanent'
          targetListener: { id: '${sub}httpListeners/lis-https' }
          includePath: true
          includeQueryString: true
        }
      }
    ]
    rewriteRuleSets: [
      {
        name: 'rw-forwarded-host'
        properties: {
          rewriteRules: [
            {
              name: 'set-x-forwarded-host'
              ruleSequence: 100
              actionSet: {
                requestHeaderConfigurations: [
                  { headerName: 'X-Forwarded-Host', headerValue: publicHostName }
                ]
              }
            }
          ]
        }
      }
    ]
    requestRoutingRules: [
      {
        name: 'rule-https'
        properties: {
          ruleType: 'Basic'
          priority: 100
          httpListener: { id: '${sub}httpListeners/lis-https' }
          backendAddressPool: { id: '${sub}backendAddressPools/pool-web' }
          backendHttpSettings: { id: '${sub}backendHttpSettingsCollection/bhs-web' }
          rewriteRuleSet: { id: '${sub}rewriteRuleSets/rw-forwarded-host' }
        }
      }
      {
        name: 'rule-http-redirect'
        properties: {
          ruleType: 'Basic'
          priority: 200
          httpListener: { id: '${sub}httpListeners/lis-http' }
          redirectConfiguration: { id: '${sub}redirectConfigurations/redirect-https' }
        }
      }
    ]
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: gateway
  properties: {
    workspaceId: workspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'ApplicationGatewayAccessLog', enabled: true }
      { category: 'ApplicationGatewayFirewallLog', enabled: true }
    ]
    metrics: [
      { category: 'AllMetrics', enabled: true }
    ]
  }
}

output publicIp string = pip.properties.ipAddress
output fqdn string = pip.properties.dnsSettings.fqdn
output gatewayName string = gateway.name
