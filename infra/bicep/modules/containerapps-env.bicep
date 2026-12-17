// Container Apps managed environment; console + system logs go to Log Analytics
// (ContainerAppConsoleLogs_CL / ContainerAppSystemLogs_CL, spec Phase 11 step 5).
param location string
param name string
param workspaceName string
param tags object = {}

resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = { name: workspaceName }

resource cae 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: law.properties.customerId
        sharedKey: law.listKeys().primarySharedKey
      }
    }
    zoneRedundant: false
    workloadProfiles: [ { name: 'Consumption', workloadProfileType: 'Consumption' } ]
  }
}

output id string = cae.id
output name string = cae.name
output defaultDomain string = cae.properties.defaultDomain
