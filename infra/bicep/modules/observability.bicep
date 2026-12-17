// Log Analytics workspace + workspace-based Application Insights (spec 7.2, Phase 2 step 1).
param location string
param workspaceName string
param appInsightsName string
@description('Operational telemetry retention (spec 7.12: 30 days in this project).')
param retentionDays int = 30
param tags object = {}

resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: workspaceName
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: retentionDays
    features: { enableLogAccessUsingOnlyResourcePermissions: true }
    workspaceCapping: { dailyQuotaGb: 2 } // cost guard-rail for a training environment
  }
}

resource appi 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  kind: 'web'
  tags: tags
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: law.id
    IngestionMode: 'LogAnalytics'
    RetentionInDays: retentionDays
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

output workspaceId string = law.id
output workspaceName string = law.name
output workspaceCustomerId string = law.properties.customerId
output appInsightsId string = appi.id
output appInsightsName string = appi.name
#disable-next-line outputs-should-not-contain-secrets // stored straight into Key Vault by main.bicep
output appInsightsConnectionString string = appi.properties.ConnectionString
