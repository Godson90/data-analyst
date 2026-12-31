// Run-token signing key and application secrets, created through ARM (works with the vault's
// public access disabled). Every role assignment is scoped to the single key or secret; no
// identity holds a vault-scope data role.
param vaultName string

@description('Map of service name to { principalId, ... } from identities.bicep.')
param identities object

@description('Expiry of the run-token key (yyyy-MM-dd). Explicit so a redeploy never changes it.')
param runTokenKeyExpiry string

@secure()
param authSecret string
@secure()
param entraWebClientSecret string
@description('Base64 PFX of the public web address certificate.')
@secure()
param tlsCert string

var cryptoUser = '12338af0-0e69-4776-bea7-57ae8d297424' // Key Vault Crypto User
var secretsUser = '4633458b-17de-408a-b874-0445c86b69e6' // Key Vault Secrets User
var mcpServices = ['mcp-ledger', 'mcp-vendor', 'mcp-docs']

resource kv 'Microsoft.KeyVault/vaults@2024-11-01' existing = {
  name: vaultName
}

resource runToken 'Microsoft.KeyVault/vaults/keys@2024-11-01' = {
  parent: kv
  name: 'run-token'
  properties: {
    kty: 'EC'
    curveName: 'P-256'
    keyOps: ['sign', 'verify']
    attributes: {
      enabled: true
      // First version's expiry; the policy below applies to rotated versions.
      exp: dateTimeToEpoch(runTokenKeyExpiry)
    }
    // Notify 30 days before expiry.
    rotationPolicy: {
      attributes: { expiryTime: 'P1Y' }
      lifetimeActions: [
        {
          trigger: { timeBeforeExpiry: 'P30D' }
          #disable-next-line BCP036 // API casing is 'Notify'; the type definition lists lower case
          action: { type: 'Notify' }
        }
      ]
    }
  }
}

resource authSecretRes 'Microsoft.KeyVault/vaults/secrets@2024-11-01' = {
  parent: kv
  name: 'auth-secret'
  properties: { value: authSecret }
}

resource webClientSecretRes 'Microsoft.KeyVault/vaults/secrets@2024-11-01' = {
  parent: kv
  name: 'entra-web-client-secret'
  properties: { value: entraWebClientSecret }
}

resource tlsCertRes 'Microsoft.KeyVault/vaults/secrets@2024-11-01' = {
  parent: kv
  name: 'tls-cert'
  properties: {
    value: tlsCert
    contentType: 'application/x-pkcs12'
  }
}

// Custom role: read the public part of a key only (RB2). Data-plane permission, no actions.
resource publicKeyReader 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: guid(resourceGroup().id, 'run-token-public-key-reader')
  properties: {
    roleName: 'Run-token public key reader (${resourceGroup().name})'
    description: 'Read properties and public material of a Key Vault key. No sign, no private key.'
    type: 'CustomRole'
    permissions: [
      {
        actions: []
        notActions: []
        dataActions: ['Microsoft.KeyVault/vaults/keys/read']
        notDataActions: []
      }
    ]
    assignableScopes: [resourceGroup().id]
  }
}

resource workerSign 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: runToken
  name: guid(runToken.id, identities.worker.principalId, cryptoUser)
  properties: {
    principalId: identities.worker.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', cryptoUser)
  }
}

resource mcpRead 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for s in mcpServices: {
    scope: runToken
    name: guid(runToken.id, identities[s].principalId, publicKeyReader.id)
    properties: {
      principalId: identities[s].principalId
      principalType: 'ServicePrincipal'
      roleDefinitionId: publicKeyReader.id
    }
  }
]

resource webAuth 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: authSecretRes
  name: guid(authSecretRes.id, identities.web.principalId, secretsUser)
  properties: {
    principalId: identities.web.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', secretsUser)
  }
}

resource webClient 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: webClientSecretRes
  name: guid(webClientSecretRes.id, identities.web.principalId, secretsUser)
  properties: {
    principalId: identities.web.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', secretsUser)
  }
}

resource appgwTls 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: tlsCertRes
  name: guid(tlsCertRes.id, identities.appgw.principalId, secretsUser)
  properties: {
    principalId: identities.appgw.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', secretsUser)
  }
}

output runTokenKeyIdWithVersion string = runToken.properties.keyUriWithVersion
output runTokenKeyUrl string = '${kv.properties.vaultUri}keys/run-token'
output tlsCertSecretId string = tlsCertRes.properties.secretUri
output authSecretUri string = authSecretRes.properties.secretUri
output entraWebClientSecretUri string = webClientSecretRes.properties.secretUri
