// One user-assigned managed identity per service. Each is granted only what that service needs
// (see secrets.bicep for Key Vault; later modules for the rest). `bootstrap` is the Postgres
// Entra administrator used by the migration job.
param location string
param tags object
param base string

var names = [
  'web'
  'api'
  'worker'
  'mcp-ledger'
  'mcp-vendor'
  'mcp-docs'
  'bootstrap'
  'loader'
  'appgw'
]

resource ids 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [
  for n in names: {
    name: 'id-${base}-${n}'
    location: location
    tags: tags
  }
]

@description('Map of service name to { id, principalId, clientId, name } (same order as `names`).')
output identities object = {
  web: {
    id: ids[0].id
    principalId: ids[0].properties.principalId
    clientId: ids[0].properties.clientId
    name: ids[0].name
  }
  api: {
    id: ids[1].id
    principalId: ids[1].properties.principalId
    clientId: ids[1].properties.clientId
    name: ids[1].name
  }
  worker: {
    id: ids[2].id
    principalId: ids[2].properties.principalId
    clientId: ids[2].properties.clientId
    name: ids[2].name
  }
  'mcp-ledger': {
    id: ids[3].id
    principalId: ids[3].properties.principalId
    clientId: ids[3].properties.clientId
    name: ids[3].name
  }
  'mcp-vendor': {
    id: ids[4].id
    principalId: ids[4].properties.principalId
    clientId: ids[4].properties.clientId
    name: ids[4].name
  }
  'mcp-docs': {
    id: ids[5].id
    principalId: ids[5].properties.principalId
    clientId: ids[5].properties.clientId
    name: ids[5].name
  }
  bootstrap: {
    id: ids[6].id
    principalId: ids[6].properties.principalId
    clientId: ids[6].properties.clientId
    name: ids[6].name
  }
  loader: {
    id: ids[7].id
    principalId: ids[7].properties.principalId
    clientId: ids[7].properties.clientId
    name: ids[7].name
  }
  appgw: {
    id: ids[8].id
    principalId: ids[8].properties.principalId
    clientId: ids[8].properties.clientId
    name: ids[8].name
  }
}
