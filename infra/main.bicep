// Azure commercial pilot (hub-and-spoke), synthetic data only. Azure Government remains the
// production target: the usgov* regions stay allowed. Subscription-scope deployment is not used;
// deploy into an existing resource group.
targetScope = 'resourceGroup'

import { cmkConfig } from 'modules/postgres.bicep'
import { imageSet, foundryDeploymentSet } from 'modules/apps.bicep'

@allowed(['eastus', 'eastus2', 'centralus', 'usgovvirginia', 'usgovarizona', 'usgovtexas'])
param location string

@allowed(['dev', 'test', 'pilot', 'prod'])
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

@description('Run-token key expiry date (yyyy-MM-dd). Explicit so a redeploy never changes it; rotate before it.')
param runTokenKeyExpiry string

@secure()
@description('Web session secret (AUTH_SECRET). Supplied at deploy time; never committed.')
param authSecret string

@secure()
@description('Entra web app client secret. Supplied at deploy time; never committed.')
param entraWebClientSecret string

@secure()
@description('Base64 PFX of the public web address certificate. Supplied at deploy time; never committed.')
param tlsCert string
@description('GUID of the custom role "Run-token public key reader" (create it from infra/roles/run-token-public-key-reader.json first; see docs/runbooks/pilot-deploy.md).')
param runTokenReaderRoleId string
param postgresSkuName string = 'Standard_D2ds_v5'
param postgresStorageGB int = 128

@description('Postgres customer-managed key (all four fields required); null uses the service-managed key.')
param postgresCustomerManagedKey cmkConfig?

@description('Public query access to Log Analytics. Leave Disabled; open temporarily only under a change record.')
@allowed(['Disabled', 'Enabled'])
param monitorQueryAccess string = 'Disabled'

@description('Operator mailbox for alert and budget notifications.')
param alertEmail string

@description('Budget start date, the first day of a month (yyyy-MM-01). Explicit so a redeploy never changes it.')
param budgetStartDate string

@description('Worker audit scan interval in seconds; must equal the worker AUDIT_FULL_VERIFY_SECONDS.')
param verifyIntervalSeconds int = 300

@description('Image per target, each ghcr.io/godson90/data-analyst-<target>@sha256:<64 hex> (digest only, never a tag). Targets: api, worker, mcp-ledger, mcp-vendor, mcp-docs, jobs, web.')
param images imageSet

@description('Entra tenant ID (GUID).')
param entraTenantId string

@description('API audience (the API app registration Application ID URI), e.g. api://<api client id>.')
param entraApiAudience string

@description('Scope the web app requests for the API, e.g. api://<api client id>/Cases.ReadWrite.')
param entraApiScope string

@description('Client ID of the web app registration (not a secret).')
param entraWebClientId string

@description('Public web host name with no scheme, e.g. audit.example.gov. Must match the certificate and the Entra redirect URI.')
param publicHostName string

@description('DNS label for the gateway public IP (<label>.<region>.cloudapp.azure.com). The user CNAMEs publicHostName to it.')
param dnsLabel string

@description('User directory JSON for the API and the pilot load (users, roles, object ids). Contains no secret.')
param userDirectoryJson string

@description('Foundry endpoint URL for ANTHROPIC_FOUNDRY_BASE_URL, e.g. https://myfoundry.services.ai.azure.com/anthropic.')
param foundryResourceEndpoint string

@description('Foundry deployment name per agent role (FOUNDRY_DEPLOYMENT_<ROLE>).')
param foundryDeployments foundryDeploymentSet

var tags = {
  app: 'state-audit-analytics'
  env: env
  dataClassification: 'confidential'
}
var suffix = uniqueString(resourceGroup().id)
var base = '${prefix}-${env}'
// The firewall's Foundry FQDN comes from the same endpoint the worker calls, so they cannot disagree.
var foundryHost = split(foundryResourceEndpoint, '/')[2]
// Shared by the spoke VNet and the firewall's source filter (avoids a network <-> firewall cycle).
var spokeAddressPrefix = '10.20.0.0/16'

module hub 'modules/hub.bicep' = {
  name: 'hub'
  params: {
    location: location
    tags: tags
    name: 'vnet-${base}-hub'
  }
}

module monitor 'modules/monitor.bicep' = {
  name: 'monitor'
  params: {
    location: location
    tags: tags
    name: 'log-${base}'
    queryAccess: monitorQueryAccess
    amplsSubnetId: hub.outputs.amplsSubnetId
    monitorZoneId: hub.outputs.monitorZoneId
    omsZoneId: hub.outputs.omsZoneId
    odsZoneId: hub.outputs.odsZoneId
    agentSvcZoneId: hub.outputs.agentSvcZoneId
    blobZoneId: hub.outputs.blobZoneId
  }
}

module alerts 'modules/alerts.bicep' = {
  name: 'alerts'
  params: {
    location: location
    tags: tags
    workspaceId: monitor.outputs.workspaceId
    base: base
    alertEmail: alertEmail
    budgetStartDate: budgetStartDate
    verifyIntervalSeconds: verifyIntervalSeconds
  }
}

module firewall 'modules/firewall.bicep' = {
  name: 'firewall'
  params: {
    location: location
    tags: tags
    name: 'afw-${base}'
    firewallSubnetId: hub.outputs.firewallSubnetId
    mgmtSubnetId: hub.outputs.firewallMgmtSubnetId
    workspaceId: monitor.outputs.workspaceId
    foundryHost: foundryHost
    spokeAddressPrefix: spokeAddressPrefix
  }
}

module network 'modules/network.bicep' = {
  name: 'network'
  params: {
    location: location
    tags: tags
    vnetName: 'vnet-${base}'
    addressPrefix: spokeAddressPrefix
    nsgName: 'nsg-${base}'
    routeTableName: 'rt-${base}-spoke'
    firewallPrivateIp: firewall.outputs.privateIp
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

module identities 'modules/identities.bicep' = {
  name: 'identities'
  params: {
    location: location
    tags: tags
    base: base
  }
}

module secrets 'modules/secrets.bicep' = {
  name: 'secrets'
  params: {
    vaultName: keyvault.outputs.keyVaultName
    identities: identities.outputs.identities
    runTokenKeyExpiry: runTokenKeyExpiry
    runTokenReaderRoleId: runTokenReaderRoleId
    authSecret: authSecret
    entraWebClientSecret: entraWebClientSecret
    tlsCert: tlsCert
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
    administrators: [
      {
        objectId: postgresAdminObjectId
        name: postgresAdminName
        principalType: postgresAdminType
      }
      {
        objectId: identities.outputs.identities.bootstrap.principalId
        name: identities.outputs.identities.bootstrap.name
        principalType: 'ServicePrincipal'
      }
    ]
    customerManagedKey: postgresCustomerManagedKey
  }
}

module apps 'modules/apps.bicep' = {
  name: 'apps'
  params: {
    location: location
    tags: tags
    base: base
    acaSubnetId: network.outputs.acaSubnetId
    acaSubnetPrefix: network.outputs.acaSubnetPrefix
    hubVnetId: hub.outputs.vnetId
    spokeVnetId: network.outputs.vnetId
    workspaceId: monitor.outputs.workspaceId
    identities: identities.outputs.identities
    images: images
    postgresHost: postgres.outputs.fqdn
    keyVaultUri: keyvault.outputs.vaultUri
    runTokenKeyUrl: secrets.outputs.runTokenKeyUrl
    runTokenKeyIdWithVersion: secrets.outputs.runTokenKeyIdWithVersion
    entraTenantId: entraTenantId
    entraApiAudience: entraApiAudience
    entraApiScope: entraApiScope
    entraWebClientId: entraWebClientId
    publicHostName: publicHostName
    userDirectoryJson: userDirectoryJson
    foundryResourceEndpoint: foundryResourceEndpoint
    foundryDeployments: foundryDeployments
    verifyIntervalSeconds: verifyIntervalSeconds
  }
}

module appgw 'modules/appgw.bicep' = {
  name: 'appgw'
  params: {
    location: location
    tags: tags
    name: 'agw-${base}'
    subnetId: hub.outputs.appGwSubnetId
    identityId: identities.outputs.identities.appgw.id
    tlsCertSecretUri: secrets.outputs.tlsCertSecretId
    publicHostName: publicHostName
    backendFqdn: apps.outputs.webFqdn
    workspaceId: monitor.outputs.workspaceId
    dnsLabel: dnsLabel
  }
}

output vnetId string = network.outputs.vnetId
output hubVnetId string = hub.outputs.vnetId
output keyVaultId string = keyvault.outputs.keyVaultId
output storageAccountId string = storage.outputs.storageAccountId
output workspaceId string = monitor.outputs.workspaceId
output postgresServerId string = postgres.outputs.serverId
output identities object = identities.outputs.identities
output runTokenKeyIdWithVersion string = secrets.outputs.runTokenKeyIdWithVersion
output runTokenKeyUrl string = secrets.outputs.runTokenKeyUrl
output tlsCertSecretId string = secrets.outputs.tlsCertSecretId
output environmentStaticIp string = apps.outputs.environmentStaticIp
output defaultDomain string = apps.outputs.defaultDomain
output webFqdn string = apps.outputs.webFqdn
output appGwPublicIp string = appgw.outputs.publicIp
output appGwFqdn string = appgw.outputs.fqdn
