// Least-privilege role assignments for the per-app managed identities.
// Identities are referenced by name (id-<app>) so every assignment name is deterministic.
param acrName string
param keyVaultName string
param serviceBusName string
param storageName string
param openAiName string
param searchName string
param apimPrincipalId string = ''

@description('All app names: AcrPull + Key Vault Secrets User')
param allApps array
@description('[{ app, topic }] -> Azure Service Bus Data Sender on the topic')
param senders array
@description('[{ app, topic }] -> Azure Service Bus Data Receiver on the topic')
param receivers array
@description('[{ app, topic }] -> Azure Service Bus Data Owner on the topic (KEDA scaler reads message counts)')
param scalers array = []
@description('Apps writing documents to Blob Storage')
param blobWriters array
@description('Apps calling Azure OpenAI and AI Search')
param aiApps array

var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  kvSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  sbSender: '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
  sbReceiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
  sbOwner: '090c5cfd-751d-490a-894a-3ce6f1109419'
  blobContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  searchIndexReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
}
func roleId(guidValue string) string => subscriptionResourceId('Microsoft.Authorization/roleDefinitions', guidValue)

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: acrName }
resource kv 'Microsoft.KeyVault/vaults@2023-07-01' existing = { name: keyVaultName }
resource sb 'Microsoft.ServiceBus/namespaces@2022-10-01-preview' existing = { name: serviceBusName }
resource st 'Microsoft.Storage/storageAccounts@2023-05-01' existing = { name: storageName }
resource aoai 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = { name: openAiName }
resource search 'Microsoft.Search/searchServices@2023-11-01' existing = { name: searchName }

resource allIds 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = [for a in allApps: { name: 'id-${a}' }]
resource senderIds 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = [for s in senders: { name: 'id-${s.app}' }]
resource receiverIds 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = [for s in receivers: { name: 'id-${s.app}' }]
resource scalerIds 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = [for s in scalers: { name: 'id-${s.app}' }]
resource blobIds 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = [for a in blobWriters: { name: 'id-${a}' }]
resource aiIds 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = [for a in aiApps: { name: 'id-${a}' }]

resource senderTopics 'Microsoft.ServiceBus/namespaces/topics@2022-10-01-preview' existing = [for s in senders: { parent: sb, name: s.topic }]
resource receiverTopics 'Microsoft.ServiceBus/namespaces/topics@2022-10-01-preview' existing = [for s in receivers: { parent: sb, name: s.topic }]
resource scalerTopics 'Microsoft.ServiceBus/namespaces/topics@2022-10-01-preview' existing = [for s in scalers: { parent: sb, name: s.topic }]

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in allApps: {
  name: guid(acr.id, a, roles.acrPull)
  scope: acr
  properties: { roleDefinitionId: roleId(roles.acrPull), principalId: allIds[i].properties.principalId, principalType: 'ServicePrincipal' }
}]

resource kvUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in allApps: {
  name: guid(kv.id, a, roles.kvSecretsUser)
  scope: kv
  properties: { roleDefinitionId: roleId(roles.kvSecretsUser), principalId: allIds[i].properties.principalId, principalType: 'ServicePrincipal' }
}]

resource sbSend 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (s, i) in senders: {
  name: guid(sb.id, s.topic, s.app, roles.sbSender)
  scope: senderTopics[i]
  properties: { roleDefinitionId: roleId(roles.sbSender), principalId: senderIds[i].properties.principalId, principalType: 'ServicePrincipal' }
}]

resource sbReceive 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (s, i) in receivers: {
  name: guid(sb.id, s.topic, s.app, roles.sbReceiver)
  scope: receiverTopics[i]
  properties: { roleDefinitionId: roleId(roles.sbReceiver), principalId: receiverIds[i].properties.principalId, principalType: 'ServicePrincipal' }
}]

resource sbScale 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (s, i) in scalers: {
  name: guid(sb.id, s.topic, s.app, roles.sbOwner)
  scope: scalerTopics[i]
  properties: { roleDefinitionId: roleId(roles.sbOwner), principalId: scalerIds[i].properties.principalId, principalType: 'ServicePrincipal' }
}]

resource blobWrite 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in blobWriters: {
  name: guid(st.id, a, roles.blobContributor)
  scope: st
  properties: { roleDefinitionId: roleId(roles.blobContributor), principalId: blobIds[i].properties.principalId, principalType: 'ServicePrincipal' }
}]

resource openAiUse 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in aiApps: {
  name: guid(aoai.id, a, roles.openAiUser)
  scope: aoai
  properties: { roleDefinitionId: roleId(roles.openAiUser), principalId: aiIds[i].properties.principalId, principalType: 'ServicePrincipal' }
}]

resource searchRead 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in aiApps: {
  name: guid(search.id, a, roles.searchIndexReader)
  scope: search
  properties: { roleDefinitionId: roleId(roles.searchIndexReader), principalId: aiIds[i].properties.principalId, principalType: 'ServicePrincipal' }
}]

// APIM (system-assigned identity) reads the JWT signing key named value from Key Vault.
resource apimKv 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(apimPrincipalId)) {
  name: guid(kv.id, 'apim', roles.kvSecretsUser)
  scope: kv
  properties: { roleDefinitionId: roleId(roles.kvSecretsUser), principalId: apimPrincipalId, principalType: 'ServicePrincipal' }
}
