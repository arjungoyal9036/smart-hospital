// Key Vault (RBAC mode) and the platform secrets. Apps read them via Key Vault references
// using their user-assigned identity (Key Vault Secrets User), never via env files.
param location string
param name string
param tenantId string = subscription().tenantId
param workspaceId string
@description('Object id of the deploying user/service principal; gets Secrets Officer so scripts can read/rotate secrets. Empty to skip.')
param deployerPrincipalId string = ''
@allowed([ 'User', 'ServicePrincipal', 'Group' ])
param deployerPrincipalType string = 'User'
@secure()
param pgAdminPassword string
@secure()
param jwtSecret string
@secure()
param patientRefHmacKey string
@secure()
param appInsightsConnectionString string
@description('Database URLs keyed by secret name, e.g. { "db-url-appointment": "postgresql+psycopg://..." }')
@secure()
param databaseUrls object
param tags object = {}

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    tenantId: tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    publicNetworkAccess: 'Enabled'
  }
}

var plainSecrets = {
  'jwt-secret': jwtSecret
  // APIM validate-jwt needs the HS256 key base64-encoded
  'jwt-signing-key-b64': base64(jwtSecret)
  'patient-ref-hmac-key': patientRefHmacKey
  'pg-admin-password': pgAdminPassword // kept so re-deployments reuse the same password
  'appinsights-connection-string': appInsightsConnectionString
}

resource secrets 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = [for s in items(union(plainSecrets, databaseUrls)): {
  parent: kv
  name: s.key
  properties: { value: s.value, contentType: 'text/plain' }
}]

var secretsOfficerRole = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7')
resource deployerAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(deployerPrincipalId)) {
  name: guid(kv.id, deployerPrincipalId, secretsOfficerRole)
  scope: kv
  properties: {
    roleDefinitionId: secretsOfficerRole
    principalId: deployerPrincipalId
    principalType: deployerPrincipalType
  }
}

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-law'
  scope: kv
  properties: {
    workspaceId: workspaceId
    logs: [ { categoryGroup: 'audit', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

output id string = kv.id
output name string = kv.name
output uri string = kv.properties.vaultUri
