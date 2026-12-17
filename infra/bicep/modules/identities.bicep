// One user-assigned managed identity per container app (least privilege, spec 6.3 / Phase 2 step 5).
param location string
param appNames array
param tags object = {}

resource ids 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [for n in appNames: {
  name: 'id-${n}'
  location: location
  tags: tags
}]

output identities array = [for (n, i) in appNames: {
  app: n
  id: ids[i].id
  clientId: ids[i].properties.clientId
  principalId: ids[i].properties.principalId
}]
