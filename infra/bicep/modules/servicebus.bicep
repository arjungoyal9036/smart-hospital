// Service Bus namespace with every topic/subscription from events/topology.json.
// Each subscription's $Default rule is replaced by a SQL filter on the `event_type`
// application (user) property, so a consumer only receives the event types it handles.
param location string
param name string
param workspaceId string
@description('Parsed events/topology.json')
param topology object
param tags object = {}

var maxDelivery = topology.max_delivery_count
var lockDuration = 'PT${topology.lock_duration_seconds}S'

var topicNames = map(items(topology.topics), t => t.key)
var subscriptions = flatten(map(items(topology.topics), t => map(items(t.value.subscriptions), s => {
  topic: t.key
  name: s.key
  filter: 'user.event_type IN (${join(map(s.value, e => '\'${e}\''), ', ')})'
})))

resource sb 'Microsoft.ServiceBus/namespaces@2022-10-01-preview' = {
  name: name
  location: location
  tags: tags
  sku: { name: 'Standard', tier: 'Standard' } // topics need Standard or Premium
  properties: {
    minimumTlsVersion: '1.2'
    disableLocalAuth: true // managed identity only (no SAS keys)
  }
}

resource topics 'Microsoft.ServiceBus/namespaces/topics@2022-10-01-preview' = [for t in topicNames: {
  parent: sb
  name: t
  properties: {
    defaultMessageTimeToLive: 'P14D'
    requiresDuplicateDetection: true // event_id is used as MessageId: duplicate publishes are dropped
    duplicateDetectionHistoryTimeWindow: 'PT10M'
    supportOrdering: true
  }
}]

resource subs 'Microsoft.ServiceBus/namespaces/topics/subscriptions@2022-10-01-preview' = [for s in subscriptions: {
  #disable-next-line use-parent-property
  name: '${sb.name}/${s.topic}/${s.name}'
  properties: {
    maxDeliveryCount: maxDelivery
    lockDuration: lockDuration
    deadLetteringOnMessageExpiration: true
    deadLetteringOnFilterEvaluationExceptions: true
    defaultMessageTimeToLive: 'P14D'
  }
  dependsOn: [ topics ]
}]

resource rules 'Microsoft.ServiceBus/namespaces/topics/subscriptions/rules@2022-10-01-preview' = [for (s, i) in subscriptions: {
  #disable-next-line use-parent-property
  name: '${sb.name}/${s.topic}/${s.name}/$Default'
  properties: {
    filterType: 'SqlFilter'
    sqlFilter: { sqlExpression: s.filter }
  }
  dependsOn: [ subs[i] ]
}]

resource diag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-law'
  scope: sb
  properties: {
    workspaceId: workspaceId
    logs: [ { categoryGroup: 'allLogs', enabled: true } ]
    metrics: [ { category: 'AllMetrics', enabled: true } ] // -> AzureMetrics (DeadletteredMessages, ActiveMessages)
  }
}

output id string = sb.id
output name string = sb.name
output fqdn string = '${sb.name}.servicebus.windows.net'
output topicNames array = topicNames
