// Action group for every Smart Hospital alert (spec Phase 16 step 1): on-call email + optional Teams webhook.
param name string = 'ag-smarthospital'
@maxLength(12)
param shortName string = 'shalerts'
param email string
@description('Teams (Workflows/Power Automate) or other incoming webhook URL. Empty to skip.')
param webhookUrl string = ''
param tags object = {}

resource ag 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: name
  location: 'global'
  tags: tags
  properties: {
    groupShortName: shortName
    enabled: true
    emailReceivers: [
      { name: 'oncall-email', emailAddress: email, useCommonAlertSchema: true }
    ]
    webhookReceivers: empty(webhookUrl) ? [] : [
      { name: 'teams-webhook', serviceUri: webhookUrl, useCommonAlertSchema: true }
    ]
  }
}

output id string = ag.id
output name string = ag.name
