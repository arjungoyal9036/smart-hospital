// Deploys the six Smart Hospital dashboards (spec 7.6) as shared Azure Workbooks bound to the
// Log Analytics workspace that backs Application Insights.
// The JSON templates are generated/edited next to this file; '__WORKSPACE_ID__' is replaced at deploy time.

@description('Azure region for the workbook resources.')
param location string = resourceGroup().location

@description('Resource id of the Log Analytics workspace (workspace-based Application Insights).')
param workspaceId string

@description('Tags applied to the workbooks.')
param tags object = {
  workload: 'smart-hospital'
  component: 'monitoring'
}

var workbooks = [
  {
    key: 'sh-01-platform-health'
    displayName: 'SH 01 Platform and Service Health'
    template: loadTextContent('01-platform-health.json')
  }
  {
    key: 'sh-02-api-dependency-performance'
    displayName: 'SH 02 API and Dependency Performance'
    template: loadTextContent('02-api-dependency-performance.json')
  }
  {
    key: 'sh-03-clinical-operations'
    displayName: 'SH 03 Clinical Operations'
    template: loadTextContent('03-clinical-operations.json')
  }
  {
    key: 'sh-04-messaging-workflow'
    displayName: 'SH 04 Messaging and Workflow'
    template: loadTextContent('04-messaging-workflow.json')
  }
  {
    key: 'sh-05-agents-llm'
    displayName: 'SH 05 Agents and LLM'
    template: loadTextContent('05-agents-llm.json')
  }
  {
    key: 'sh-06-security-audit'
    displayName: 'SH 06 Security and Audit'
    template: loadTextContent('06-security-audit.json')
  }
]

resource workbook 'Microsoft.Insights/workbooks@2023-06-01' = [for wb in workbooks: {
  name: guid(resourceGroup().id, wb.key)
  location: location
  kind: 'shared'
  tags: union(tags, {
    'hidden-title': wb.displayName
  })
  properties: {
    displayName: wb.displayName
    category: 'workbook'
    sourceId: toLower(workspaceId)
    version: 'Notebook/1.0'
    serializedData: replace(wb.template, '__WORKSPACE_ID__', workspaceId)
  }
}]

output workbookIds array = [for (wb, i) in workbooks: {
  name: wb.displayName
  id: workbook[i].id
}]
