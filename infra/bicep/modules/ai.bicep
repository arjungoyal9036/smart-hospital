// Azure OpenAI (chat + embedding deployments) and Azure AI Search (RAG knowledge base).
// Local (key) auth is disabled on OpenAI: agents authenticate with managed identity.
param location string
param openAiName string
param searchName string
param workspaceId string
param chatModelName string = 'gpt-5-mini'
param chatModelVersion string = '2025-08-07'
param chatDeploymentName string = 'chat'
param chatCapacity int = 30
param embedModelName string = 'text-embedding-3-small'
param embedModelVersion string = '1'
param embedDeploymentName string = 'embed'
param embedCapacity int = 30
@allowed([ 'free', 'basic', 'standard' ])
param searchSku string = 'basic'
param tags object = {}

resource aoai 'Microsoft.CognitiveServices/accounts@2024-10-01' = {
  name: openAiName
  location: location
  tags: tags
  kind: 'OpenAI'
  sku: { name: 'S0' }
  properties: {
    customSubDomainName: openAiName
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: true
  }
}

resource chat 'Microsoft.CognitiveServices/accounts/deployments@2024-10-01' = {
  parent: aoai
  name: chatDeploymentName
  sku: { name: 'GlobalStandard', capacity: chatCapacity } // capacity in thousands of tokens per minute
  properties: {
    model: { format: 'OpenAI', name: chatModelName, version: chatModelVersion }
    raiPolicyName: 'Microsoft.DefaultV2'
  }
}

resource embed 'Microsoft.CognitiveServices/accounts/deployments@2024-10-01' = {
  parent: aoai
  name: embedDeploymentName
  sku: { name: 'Standard', capacity: embedCapacity }
  properties: {
    model: { format: 'OpenAI', name: embedModelName, version: embedModelVersion }
  }
  dependsOn: [ chat ] // deployments on one account must be created sequentially
}

resource search 'Microsoft.Search/searchServices@2023-11-01' = {
  name: searchName
  location: location
  tags: tags
  sku: { name: searchSku }
  properties: {
    replicaCount: 1
    partitionCount: 1
    publicNetworkAccess: 'enabled'
    // Allow Entra ID (RBAC) tokens; keys stay available for the one-off indexing script.
    authOptions: { aadOrApiKey: { aadAuthFailureMode: 'http401WithBearerChallenge' } }
  }
}

resource aoaiDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-law'
  scope: aoai
  properties: {
    workspaceId: workspaceId
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

resource searchDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-law'
  scope: search
  properties: {
    workspaceId: workspaceId
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ]
  }
}

output openAiId string = aoai.id
output openAiName string = aoai.name
output openAiEndpoint string = aoai.properties.endpoint
output chatDeployment string = chat.name
output embedDeployment string = embed.name
output searchId string = search.id
output searchName string = search.name
output searchEndpoint string = 'https://${search.name}.search.windows.net'
