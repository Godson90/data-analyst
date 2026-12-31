// Internal Container Apps environment (no public endpoint) running the web, API, worker, the three
// read-only tool servers and two manual jobs. Every app and job has its own managed identity and
// logs in to Postgres with it (Entra token as the password); no secret is an app setting. The only
// secrets are two Key Vault references on the web app. Images are public GHCR packages deployed by
// digest, so there is no registry credential block.
param location string
param tags object
param base string
param acaSubnetId string

@description('CIDR of snet-aca. The api and tool servers accept ingress only from it (apps in this environment).')
param acaSubnetPrefix string
param hubVnetId string
param spokeVnetId string
param workspaceId string

@description('Map of service name to { id, principalId, clientId, name } from identities.bicep.')
param identities object

@description('Image reference per target, each ghcr.io/godson90/data-analyst-<target>@sha256:<64 hex>. Digest only, never a tag.')
param images imageSet

@description('Postgres server FQDN.')
param postgresHost string

@description('Key Vault URI with a trailing slash, e.g. https://kv-x.vault.azure.net/.')
param keyVaultUri string

@description('Versionless run-token key URL; tool servers load every enabled version of its public key.')
param runTokenKeyUrl string

@description('Run-token key id with version; the worker signs with it.')
param runTokenKeyIdWithVersion string
param entraTenantId string
param entraApiAudience string
param entraApiScope string
param entraWebClientId string

@description('Public web host name with no scheme; the web origin and AUTH_URL derive from it.')
param publicHostName string

@description('User directory JSON (users, roles) read by the API and the pilot load; contains no secret.')
param userDirectoryJson string

@description('Foundry model endpoint, https://<resource>.services.ai.azure.com/anthropic (ANTHROPIC_FOUNDRY_BASE_URL). No key: the worker identity signs in with Entra.')
param foundryResourceEndpoint string

@description('Foundry deployment name per agent role (FOUNDRY_DEPLOYMENT_<ROLE>).')
param foundryDeployments foundryDeploymentSet

@description('Seconds between full audit scans; the same value feeds alerts.bicep.')
param verifyIntervalSeconds int

@export()
type imageSet = {
  api: string
  worker: string
  @description('Tool server images.')
  'mcp-ledger': string
  'mcp-vendor': string
  'mcp-docs': string
  @description('Bootstrap and pilot-load jobs.')
  jobs: string
  web: string
}

@export()
type foundryDeploymentSet = {
  triage: string
  invoice_document: string
  vendor: string
  critic: string
  workpaper: string
  judge: string
}

resource env 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: 'cae-${base}'
  location: location
  tags: tags
  properties: {
    vnetConfiguration: {
      internal: true
      infrastructureSubnetId: acaSubnetId
    }
    workloadProfiles: [
      { name: 'Consumption', workloadProfileType: 'Consumption' }
    ]
    peerTrafficConfiguration: { encryption: { enabled: true } }
    appLogsConfiguration: { destination: 'azure-monitor' }
    zoneRedundant: false
  }
}

resource envDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: env
  properties: {
    workspaceId: workspaceId
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'ContainerAppConsoleLogs', enabled: true }
      { category: 'ContainerAppSystemLogs', enabled: true }
    ]
    metrics: [
      { category: 'AllMetrics', enabled: true }
    ]
  }
}

module dns 'apps-dns.bicep' = {
  name: 'apps-dns'
  params: {
    tags: tags
    zoneName: env.properties.defaultDomain
    staticIp: env.properties.staticIp
    hubVnetId: hubVnetId
    spokeVnetId: spokeVnetId
  }
}

var domain = env.properties.defaultDomain

// Internal ingress for the api and tool servers: only callers inside the environment's subnet.
var subnetOnly = [
  {
    name: 'allow-snet-aca'
    description: 'Callers inside the Container Apps subnet only'
    ipAddressRange: acaSubnetPrefix
    action: 'Allow'
  }
]

// Bootstrap principals: each service identity and the group role its Postgres login joins.
var principals = [
  { login: identities.api.name, object_id: identities.api.principalId, member_of: 'app_runtime' }
  { login: identities.worker.name, object_id: identities.worker.principalId, member_of: 'app_runtime' }
  { login: identities.loader.name, object_id: identities.loader.principalId, member_of: 'app_runtime' }
  { login: identities['mcp-ledger'].name, object_id: identities['mcp-ledger'].principalId, member_of: 'mcp_reader' }
  { login: identities['mcp-vendor'].name, object_id: identities['mcp-vendor'].principalId, member_of: 'mcp_reader' }
  { login: identities['mcp-docs'].name, object_id: identities['mcp-docs'].principalId, member_of: 'mcp_reader' }
]

resource web 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-${base}-web'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities.web.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 3000
        transport: 'auto'
        allowInsecure: false
      }
      secrets: [
        {
          name: 'auth-secret'
          keyVaultUrl: '${keyVaultUri}secrets/auth-secret'
          identity: identities.web.id
        }
        {
          name: 'entra-web-client-secret'
          keyVaultUrl: '${keyVaultUri}secrets/entra-web-client-secret'
          identity: identities.web.id
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'web'
          image: images.web
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'APP_ENV', value: 'pilot' }
            { name: 'AZURE_CLIENT_ID', value: identities.web.clientId }
            { name: 'API_BASE_URL', value: 'https://ca-${base}-api.internal.${domain}' }
            { name: 'AUTH_URL', value: 'https://${publicHostName}' }
            { name: 'AUTH_TRUST_HOST', value: 'true' }
            { name: 'AUTH_MICROSOFT_ENTRA_ID_ID', value: entraWebClientId }
            { name: 'AUTH_MICROSOFT_ENTRA_ID_ISSUER', value: '${environment().authentication.loginEndpoint}${entraTenantId}/v2.0' }
            { name: 'ENTRA_API_SCOPE', value: entraApiScope }
            { name: 'AUTH_SECRET', secretRef: 'auth-secret' }
            { name: 'AUTH_MICROSOFT_ENTRA_ID_SECRET', secretRef: 'entra-web-client-secret' }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: { path: '/healthz', port: 3000 }
              initialDelaySeconds: 10
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: { path: '/healthz', port: 3000 }
              initialDelaySeconds: 5
              periodSeconds: 10
            }
          ]
          volumeMounts: [{ volumeName: 'next-cache', mountPath: '/app/.next/cache' }]
        }
      ]
      volumes: [{ name: 'next-cache', storageType: 'EmptyDir' }]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource api 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-${base}-api'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities.api.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: subnetOnly
      }
    }
    template: {
      containers: [
        {
          name: 'api'
          image: images.api
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'APP_ENV', value: 'pilot' }
            { name: 'AZURE_CLIENT_ID', value: identities.api.clientId }
            { name: 'DATABASE_ENTRA_AUTH', value: '1' }
            { name: 'DATABASE_URL', value: 'postgresql://${identities.api.name}@${postgresHost}/audit?sslmode=require' }
            { name: 'ENTRA_TENANT_ID', value: entraTenantId }
            { name: 'ENTRA_API_AUDIENCE', value: entraApiAudience }
            { name: 'WEB_ORIGIN', value: 'https://${publicHostName}' }
            { name: 'AUDIT_FULL_VERIFY_SECONDS', value: string(verifyIntervalSeconds) }
            { name: 'USER_DIRECTORY_JSON', value: userDirectoryJson }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: { path: '/healthz', port: 8000 }
              initialDelaySeconds: 10
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: { path: '/healthz', port: 8000 }
              initialDelaySeconds: 5
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource worker 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-${base}-worker'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities.worker.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
    }
    template: {
      containers: [
        {
          name: 'worker'
          image: images.worker
          resources: { cpu: json('1'), memory: '2Gi' }
          env: [
            { name: 'APP_ENV', value: 'pilot' }
            { name: 'AZURE_CLIENT_ID', value: identities.worker.clientId }
            { name: 'DATABASE_ENTRA_AUTH', value: '1' }
            { name: 'DATABASE_URL', value: 'postgresql://${identities.worker.name}@${postgresHost}/audit?sslmode=require' }
            { name: 'AGENT_TOOLS', value: 'http' }
            { name: 'MCP_LEDGER_URL', value: 'https://ca-${base}-mcp-ledger.internal.${domain}/mcp' }
            { name: 'MCP_VENDOR_URL', value: 'https://ca-${base}-mcp-vendor.internal.${domain}/mcp' }
            { name: 'MCP_DOCS_URL', value: 'https://ca-${base}-mcp-docs.internal.${domain}/mcp' }
            { name: 'MCP_RUN_TOKEN_KEY_VAULT_KEY_ID', value: runTokenKeyIdWithVersion }
            { name: 'MODEL_PROVIDER', value: 'foundry' }
            { name: 'FOUNDRY_AUTH', value: 'entra' }
            { name: 'ANTHROPIC_FOUNDRY_BASE_URL', value: foundryResourceEndpoint }
            { name: 'FOUNDRY_DEPLOYMENT_TRIAGE', value: foundryDeployments.triage }
            { name: 'FOUNDRY_DEPLOYMENT_INVOICE_DOCUMENT', value: foundryDeployments.invoice_document }
            { name: 'FOUNDRY_DEPLOYMENT_VENDOR', value: foundryDeployments.vendor }
            { name: 'FOUNDRY_DEPLOYMENT_CRITIC', value: foundryDeployments.critic }
            { name: 'FOUNDRY_DEPLOYMENT_WORKPAPER', value: foundryDeployments.workpaper }
            { name: 'FOUNDRY_DEPLOYMENT_JUDGE', value: foundryDeployments.judge }
            { name: 'AUDIT_FULL_VERIFY_SECONDS', value: string(verifyIntervalSeconds) }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource mcpLedger 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-${base}-mcp-ledger'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities['mcp-ledger'].id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        targetPort: 8080
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: subnetOnly
      }
    }
    template: {
      containers: [
        {
          name: 'mcp-ledger'
          image: images['mcp-ledger']
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'APP_ENV', value: 'pilot' }
            { name: 'AZURE_CLIENT_ID', value: identities['mcp-ledger'].clientId }
            { name: 'DATABASE_ENTRA_AUTH', value: '1' }
            { name: 'MCP_DATABASE_URL', value: 'postgresql://${identities['mcp-ledger'].name}@${postgresHost}/audit?sslmode=require' }
            { name: 'MCP_BIND_HOST', value: '0.0.0.0' }
            { name: 'MCP_RUN_TOKEN_KEY_VAULT_KEY', value: runTokenKeyUrl }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: { path: '/healthz', port: 8080 }
              initialDelaySeconds: 10
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: { path: '/healthz', port: 8080 }
              initialDelaySeconds: 5
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource mcpVendor 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-${base}-mcp-vendor'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities['mcp-vendor'].id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        targetPort: 8080
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: subnetOnly
      }
    }
    template: {
      containers: [
        {
          name: 'mcp-vendor'
          image: images['mcp-vendor']
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'APP_ENV', value: 'pilot' }
            { name: 'AZURE_CLIENT_ID', value: identities['mcp-vendor'].clientId }
            { name: 'DATABASE_ENTRA_AUTH', value: '1' }
            { name: 'MCP_DATABASE_URL', value: 'postgresql://${identities['mcp-vendor'].name}@${postgresHost}/audit?sslmode=require' }
            { name: 'MCP_BIND_HOST', value: '0.0.0.0' }
            { name: 'MCP_RUN_TOKEN_KEY_VAULT_KEY', value: runTokenKeyUrl }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: { path: '/healthz', port: 8080 }
              initialDelaySeconds: 10
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: { path: '/healthz', port: 8080 }
              initialDelaySeconds: 5
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource mcpDocs 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'ca-${base}-mcp-docs'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities['mcp-docs'].id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: false
        targetPort: 8080
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: subnetOnly
      }
    }
    template: {
      containers: [
        {
          name: 'mcp-docs'
          image: images['mcp-docs']
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'APP_ENV', value: 'pilot' }
            { name: 'AZURE_CLIENT_ID', value: identities['mcp-docs'].clientId }
            { name: 'DATABASE_ENTRA_AUTH', value: '1' }
            { name: 'MCP_DATABASE_URL', value: 'postgresql://${identities['mcp-docs'].name}@${postgresHost}/audit?sslmode=require' }
            { name: 'MCP_BIND_HOST', value: '0.0.0.0' }
            { name: 'MCP_RUN_TOKEN_KEY_VAULT_KEY', value: runTokenKeyUrl }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: { path: '/healthz', port: 8080 }
              initialDelaySeconds: 10
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: { path: '/healthz', port: 8080 }
              initialDelaySeconds: 5
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource bootstrapJob 'Microsoft.App/jobs@2025-01-01' = {
  name: 'caj-${base}-bootstrap'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities.bootstrap.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 1800
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
    }
    template: {
      containers: [
        {
          name: 'bootstrap'
          image: images.jobs
          resources: { cpu: json('0.5'), memory: '1Gi' }
          command: ['python', '-m', 'scripts.bootstrap_db']
          args: [
            '--url'
            'postgresql://${identities.bootstrap.name}@${postgresHost}/audit?sslmode=require'
            '--principals'
            string(principals)
          ]
          env: [
            { name: 'APP_ENV', value: 'pilot' }
            { name: 'AZURE_CLIENT_ID', value: identities.bootstrap.clientId }
            { name: 'DATABASE_ENTRA_AUTH', value: '1' }
            { name: 'DATABASE_URL', value: 'postgresql://${identities.bootstrap.name}@${postgresHost}/audit?sslmode=require' }
          ]
        }
      ]
    }
  }
}

resource pilotLoadJob 'Microsoft.App/jobs@2025-01-01' = {
  name: 'caj-${base}-pilot-load'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identities.loader.id}': {} }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 1800
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
    }
    template: {
      containers: [
        {
          name: 'pilot-load'
          image: images.jobs
          resources: { cpu: json('0.5'), memory: '1Gi' }
          command: ['python', '-m', 'scripts.pilot_load']
          args: [
            '--url'
            'postgresql://${identities.loader.name}@${postgresHost}/audit?sslmode=require'
            '--users-json'
            'USER_DIRECTORY_JSON'
            '--workdir'
            '/work'
            '--if-empty'
          ]
          env: [
            { name: 'APP_ENV', value: 'pilot' }
            { name: 'AZURE_CLIENT_ID', value: identities.loader.clientId }
            { name: 'DATABASE_ENTRA_AUTH', value: '1' }
            { name: 'DATABASE_URL', value: 'postgresql://${identities.loader.name}@${postgresHost}/audit?sslmode=require' }
            { name: 'USER_DIRECTORY_JSON', value: userDirectoryJson }
          ]
          volumeMounts: [{ volumeName: 'work', mountPath: '/work' }]
        }
      ]
      volumes: [{ name: 'work', storageType: 'EmptyDir' }]
    }
  }
}

output environmentStaticIp string = env.properties.staticIp
output defaultDomain string = env.properties.defaultDomain
output webFqdn string = web.properties.configuration.ingress.fqdn
