// Log Analytics workspace: sink for Key Vault and storage diagnostic settings.
param location string
param tags object
param name string
@minValue(30)
@maxValue(730)
param retentionInDays int = 365

resource workspace 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: retentionInDays
    // Ingest/query only through private links once AMPLS is in place (post-ATO).
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
    features: {
      disableLocalAuth: true
    }
  }
}

output workspaceId string = workspace.id
output workspaceName string = workspace.name
