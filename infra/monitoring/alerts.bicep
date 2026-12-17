// Smart Hospital alert rules - implements every row of spec 7.7 plus the "alert: yes" codes of 7.9.
// Rule names, conditions and runbook anchors are listed in monitoring/alerts/README.md;
// each alert carries a `runbook` custom property pointing at monitoring/runbook.md#<rule-name>.
param location string
param workspaceId string
param appInsightsId string
param actionGroupId string
param serviceBusId string
param containerAppNames array
@description('https://<gateway fqdn>/health')
param gatewayHealthUrl string
@description('Anonymous synthetic URL for the slot-search path: <entry>/synthetic/search-slots on the gateway (readiness of appointment-service and doctor-staff-service). Web tests cannot send a JWT, so the protected /api/appointment/slots route would always return 401.')
param searchSlotsUrl string
param dailyTokenBudget int = 200000
@description('max_connections of the PostgreSQL SKU (Standard_B1ms = 50).')
param postgresMaxConnections int = 50
@description('Minutes within which a critical lab value must be acknowledged.')
param criticalAckTargetMinutes int = 15
param runbookBaseUrl string
param tags object = {}

var appInsightsName = last(split(appInsightsId, '/'))
var actions = { actionGroups: [ actionGroupId ] }

// ============================================================ availability (Service down, Sev 1)
@description('Availability test locations (3 locations; alert when >= 2 fail).')
param webTestLocations array = [ 'apac-sg-sin-azr', 'apac-hk-hkn-azr', 'emea-nl-ams-azr' ]

var webTests = [
  {
    name: 'sh-webtest-gateway-health'
    alert: 'sh-service-down-gateway-health'
    title: 'Gateway /health'
    url: gatewayHealthUrl
    headers: []
  }
  {
    name: 'sh-webtest-search-slots'
    alert: 'sh-service-down-search-slots'
    title: 'Synthetic: slot-search path (gateway -> appointment -> doctor-staff)'
    url: searchSlotsUrl
    headers: []
  }
]

resource tests 'Microsoft.Insights/webtests@2022-06-15' = [for t in webTests: {
  name: t.name
  location: location
  tags: union(tags, { 'hidden-link:${appInsightsId}': 'Resource' })
  kind: 'standard'
  properties: {
    SyntheticMonitorId: t.name
    Name: t.title
    Kind: 'standard'
    Enabled: true
    Frequency: 300
    Timeout: 30
    RetryEnabled: true
    Locations: [for l in webTestLocations: { Id: l }]
    Request: {
      RequestUrl: t.url
      HttpVerb: 'GET'
      ParseDependentRequests: false
      Headers: t.headers
    }
    ValidationRules: {
      ExpectedHttpStatusCode: 200
      SSLCheck: true
      SSLCertRemainingLifetimeCheck: 7
    }
  }
}]

resource availabilityAlerts 'Microsoft.Insights/metricAlerts@2018-03-01' = [for (t, i) in webTests: {
  name: t.alert
  location: 'global'
  tags: tags
  properties: {
    description: 'Service down: availability test "${t.title}" failing from 2+ locations. Runbook: ${runbookBaseUrl}#${t.alert}'
    severity: 1
    enabled: true
    scopes: [ tests[i].id, appInsightsId ]
    evaluationFrequency: 'PT1M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.WebtestLocationAvailabilityCriteria'
      webTestId: tests[i].id
      componentId: appInsightsId
      failedLocationCount: 2
    }
    actions: [ { actionGroupId: actionGroupId, webHookProperties: { runbook: '${runbookBaseUrl}#${t.alert}' } } ]
  }
}]

// ============================================================ per container app metric alerts
resource apps 'Microsoft.App/containerApps@2024-03-01' existing = [for n in containerAppNames: { name: n }]

// Service down: no healthy replica (Sev 1)
resource noReplica 'Microsoft.Insights/metricAlerts@2018-03-01' = [for (n, i) in containerAppNames: {
  name: 'sh-no-healthy-replica-${n}'
  location: 'global'
  tags: tags
  properties: {
    description: 'Service down: ${n} has no running replica. Runbook: ${runbookBaseUrl}#sh-no-healthy-replica-app'
    severity: 1
    enabled: true
    scopes: [ apps[i].id ]
    evaluationFrequency: 'PT1M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [ {
        name: 'replicas'
        criterionType: 'StaticThresholdCriterion'
        metricNamespace: 'Microsoft.App/containerApps'
        metricName: 'Replicas'
        timeAggregation: 'Maximum'
        operator: 'LessThan'
        threshold: 1
      } ]
    }
    actions: [ { actionGroupId: actionGroupId, webHookProperties: { runbook: '${runbookBaseUrl}#sh-no-healthy-replica-app' } } ]
  }
}]

// Container instability: more than 3 restarts in 15 minutes (Sev 2)
resource restarts 'Microsoft.Insights/metricAlerts@2018-03-01' = [for (n, i) in containerAppNames: {
  name: 'sh-container-restarts-${n}'
  location: 'global'
  tags: tags
  properties: {
    description: 'Container instability: ${n} restarted more than 3 times in 15 minutes. Runbook: ${runbookBaseUrl}#sh-container-restarts-app'
    severity: 2
    enabled: true
    scopes: [ apps[i].id ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [ {
        name: 'restarts'
        criterionType: 'StaticThresholdCriterion'
        metricNamespace: 'Microsoft.App/containerApps'
        metricName: 'RestartCount'
        timeAggregation: 'Total'
        operator: 'GreaterThan'
        threshold: 3
      } ]
    }
    actions: [ { actionGroupId: actionGroupId, webHookProperties: { runbook: '${runbookBaseUrl}#sh-container-restarts-app' } } ]
  }
}]

// ============================================================ Service Bus metric alerts
// Dead-letter: a dead-lettered message present for the whole 15-minute window (=> older than 15 min). Sev 2
resource deadLetterAged 'Microsoft.Insights/metricAlerts@2018-03-01' = if (!empty(serviceBusId)) {
  name: 'sh-dead-letter-aged'
  location: 'global'
  tags: tags
  properties: {
    description: 'Dead-letter messages older than 15 minutes on a topic. Runbook: ${runbookBaseUrl}#sh-dead-letter-aged'
    severity: 2
    enabled: true
    scopes: [ serviceBusId ]
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [ {
        name: 'deadletter'
        criterionType: 'StaticThresholdCriterion'
        metricNamespace: 'Microsoft.ServiceBus/namespaces'
        metricName: 'DeadletteredMessages'
        timeAggregation: 'Minimum'
        operator: 'GreaterThan'
        threshold: 0
        dimensions: [ { name: 'EntityName', operator: 'Include', values: [ '*' ] } ]
      } ]
    }
    actions: [ { actionGroupId: actionGroupId, webHookProperties: { runbook: '${runbookBaseUrl}#sh-dead-letter-aged' } } ]
  }
}

// Event backlog on critical topics: messages continuously waiting for 5 minutes (metric granularity
// does not allow 2 minutes; sh-event-backlog-age below implements the exact 2-minute age rule). Sev 2
resource backlog 'Microsoft.Insights/metricAlerts@2018-03-01' = if (!empty(serviceBusId)) {
  name: 'sh-event-backlog-critical'
  location: 'global'
  tags: tags
  properties: {
    description: 'Event backlog: active messages not draining on lab/prescription topics. Runbook: ${runbookBaseUrl}#sh-event-backlog-critical'
    severity: 2
    enabled: true
    scopes: [ serviceBusId ]
    evaluationFrequency: 'PT1M'
    windowSize: 'PT5M'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [ {
        name: 'active'
        criterionType: 'StaticThresholdCriterion'
        metricNamespace: 'Microsoft.ServiceBus/namespaces'
        metricName: 'ActiveMessages'
        timeAggregation: 'Minimum'
        operator: 'GreaterThan'
        threshold: 0
        dimensions: [ { name: 'EntityName', operator: 'Include', values: [ 'lab-events', 'emr-events', 'pharmacy-events' ] } ]
      } ]
    }
    actions: [ { actionGroupId: actionGroupId, webHookProperties: { runbook: '${runbookBaseUrl}#sh-event-backlog-critical' } } ]
  }
}

// ============================================================ log (KQL) alerts against the workspace
var criticalEvents = '\'LabOrdered\',\'LabResultReady\',\'CriticalLabValueDetected\',\'PrescriptionIssued\',\'MedicationDispensed\''

var logAlerts = [
  {
    name: 'sh-high-failure-rate'
    severity: 2
    description: 'High failure rate: failed requests above 5% for 5 minutes on a service.'
    frequency: 'PT5M'
    window: 'PT5M'
    dimensions: [ 'AppRoleName' ]
    query: '''
AppRequests
| summarize total = count(), failed = countif(Success == false) by AppRoleName
| where total >= 20
| extend failure_rate_pct = round(100.0 * failed / total, 2)
| where failure_rate_pct > 5
'''
  }
  {
    name: 'sh-booking-latency-p95'
    severity: 3
    description: 'Booking latency: p95 of POST /v1/appointments above 800 ms for 10 minutes.'
    frequency: 'PT5M'
    window: 'PT10M'
    dimensions: []
    query: '''
AppRequests
| where AppRoleName == 'appointment-service' and Name == 'POST /v1/appointments'
| summarize p95_ms = percentile(DurationMs, 95), calls = count()
| where calls >= 5 and p95_ms > 800
'''
  }
  {
    name: 'sh-dead-letter-burst'
    severity: 2
    description: 'Dead-letter messages: more than 5 messages dead-lettered in 10 minutes.'
    frequency: 'PT5M'
    window: 'PT10M'
    dimensions: []
    query: '''
AppMetrics
| where Name == 'sh.events.dead_lettered'
| summarize dead_lettered = sum(Sum), event_types = make_set(tostring(Properties.event_type), 10)
| where dead_lettered > 5
'''
  }
  {
    name: 'sh-event-backlog-age'
    severity: 2
    description: 'Event backlog: oldest consumed lab/prescription event waited more than 2 minutes.'
    frequency: 'PT5M'
    window: 'PT5M'
    dimensions: [ 'event_type' ]
    query: replace('''
union AppRequests, AppDependencies
| where Name == 'event.consume'
| extend event_type = tostring(Properties.event_type), latency_ms = todouble(Properties.latency_ms)
| where event_type in (__CRITICAL__)
| summarize max_latency_ms = max(latency_ms) by event_type, AppRoleName
| where max_latency_ms > 120000
''', '__CRITICAL__', criticalEvents)
  }
  {
    name: 'sh-critical-lab-late'
    severity: 1
    description: 'Critical lab alert late: CriticalLabValueDetected not acknowledged within the target time.'
    frequency: 'PT5M'
    window: 'PT30M'
    dimensions: []
    query: replace('''
let target = __TARGET__m;
let late_metric = AppMetrics
    | where Name == 'sh.lab.critical_alerts' and tostring(Properties.status) == 'late'
    | summarize late = sum(Sum)
    | where late > 0
    | project source = 'metric', correlation_id = '', late;
let detected = AppTraces
    | where Message == 'lab.critical.detected' or tostring(Properties.event) == 'lab.critical.detected'
    | where TimeGenerated < ago(target)
    | project correlation_id = tostring(Properties.correlation_id);
let acknowledged = AppTraces
    | where Message == 'lab.critical.acknowledged' or tostring(Properties.event) == 'lab.critical.acknowledged'
    | distinct correlation_id = tostring(Properties.correlation_id);
let unacknowledged = detected
    | join kind=leftanti acknowledged on correlation_id
    | summarize late = todouble(count()) by correlation_id
    | project source = 'trace', correlation_id, late;
union late_metric, unacknowledged
''', '__TARGET__', string(criticalAckTargetMinutes))
  }
  {
    name: 'sh-database-pressure'
    severity: 3
    description: 'Database pressure: PostgreSQL CPU above 85% or connection use above 80% for 10 minutes.'
    frequency: 'PT5M'
    window: 'PT10M'
    dimensions: [ 'Resource' ]
    query: replace('''
AzureMetrics
| where ResourceProvider == 'MICROSOFT.DBFORPOSTGRESQL'
| where MetricName in ('cpu_percent', 'active_connections')
| summarize cpu_pct = avgif(Average, MetricName == 'cpu_percent'),
            connections = maxif(Maximum, MetricName == 'active_connections') by Resource
| extend connection_pct = round(100.0 * connections / __MAXCONN__, 1)
| where cpu_pct > 85 or connection_pct > 80
''', '__MAXCONN__', string(postgresMaxConnections))
  }
  {
    name: 'sh-llm-throttling'
    severity: 3
    description: 'LLM throttling: Azure OpenAI 429 rate above 10% for 10 minutes.'
    frequency: 'PT5M'
    window: 'PT10M'
    dimensions: []
    query: '''
let calls = toscalar(union AppDependencies, AppRequests | where Name == 'llm.call' | count);
AppMetrics
| where Name == 'sh.llm.errors' and tostring(Properties.code) == '429'
| summarize throttled = sum(Sum)
| extend llm_calls = calls, throttle_rate_pct = iff(calls == 0, 100.0, round(100.0 * throttled / calls, 1))
| where throttled >= 3 and throttle_rate_pct > 10
'''
  }
  {
    name: 'sh-guardrail-spike'
    severity: 3
    description: 'Guardrail spike: guardrail blocks in the last hour above 3x the daily hourly baseline.'
    frequency: 'PT15M'
    window: 'P1D'
    dimensions: []
    query: '''
let blocks = AppMetrics | where Name == 'sh.agent.guardrail_blocks';
let baseline_hourly = toscalar(blocks | where TimeGenerated < ago(1h) | summarize sum(Sum)) / 23.0;
blocks
| where TimeGenerated >= ago(1h)
| summarize last_hour = sum(Sum), rules = make_set(tostring(Properties.rule), 10)
| extend baseline_hourly = coalesce(baseline_hourly, 0.0)
| where last_hour >= 5 and last_hour > 3 * baseline_hourly
'''
  }
  {
    name: 'sh-suspicious-access-burst'
    severity: 2
    description: 'Suspicious access: more than 10 forbidden/invalid-token requests in 5 minutes from one source or role.'
    frequency: 'PT5M'
    window: 'PT5M'
    dimensions: [ 'key' ]
    query: '''
let app_denials = AppTraces
    | extend ev = coalesce(tostring(Properties.event), Message), code = tostring(Properties.error_code)
    | where ev in ('access.denied', 'auth.login_failed', 'auth.token_invalid') or code in ('AUTH_INVALID', 'AUTH_FORBIDDEN')
    | project source = coalesce(tostring(Properties.source_ip), ClientIP), role = tostring(Properties.user_role);
// requests rejected at the edge by APIM validate-jwt never reach the app
let edge_denials = AppRequests
    | where AppRoleName has 'apim' and ResultCode in ('401', '403')
    | project source = ClientIP, role = '';
let denials = union app_denials, edge_denials;
union
    (denials | where isnotempty(source) and source != '0.0.0.0' | summarize attempts = count() by key = strcat('source:', source)),
    (denials | where isnotempty(role) | summarize attempts = count() by key = strcat('role:', role))
| where attempts > 10
'''
  }
  {
    name: 'sh-after-hours-restricted-access'
    severity: 2
    description: 'Suspicious access: restricted records accessed outside working hours (08:00-20:00 IST).'
    frequency: 'PT15M'
    window: 'PT15M'
    dimensions: [ 'user_role' ]
    query: '''
AppTraces
| where tostring(Properties.audit) in~ ('true', '1')
| extend local_hour = datetime_part('hour', TimeGenerated + 5h + 30m)
| where local_hour < 8 or local_hour >= 20
| summarize accesses = count(), operations = make_set(tostring(Properties.operation), 10) by user_role = tostring(Properties.user_role), AppRoleName
'''
  }
  {
    name: 'sh-token-budget-daily'
    severity: 3
    description: 'Token budget: an agent used more LLM tokens today than DAILY_TOKEN_BUDGET.'
    frequency: 'PT1H'
    window: 'P1D'
    dimensions: [ 'agent' ]
    query: replace('''
AppMetrics
| where Name == 'sh.llm.tokens' and TimeGenerated >= startofday(now())
| summarize tokens = sum(Sum) by agent = tostring(Properties.agent)
| where tokens > __BUDGET__
''', '__BUDGET__', string(dailyTokenBudget))
  }
  {
    name: 'sh-agent-failures'
    severity: 3
    description: 'Agent reliability: more than 20% of agent runs failed in 10 minutes (e.g. wrong model deployment).'
    frequency: 'PT5M'
    window: 'PT10M'
    dimensions: [ 'agent' ]
    query: '''
AppMetrics
| where Name == 'sh.agent.runs'
| summarize total = sum(Sum), failed = sumif(Sum, tostring(Properties.status) == 'failed') by agent = tostring(Properties.agent)
| where total >= 3 and failed / total > 0.2
'''
  }
  {
    name: 'sh-config-error'
    severity: 1
    description: 'CONFIG_ERROR: a service is missing configuration or a secret.'
    frequency: 'PT5M'
    window: 'PT5M'
    dimensions: [ 'AppRoleName' ]
    query: '''
union AppTraces, AppExceptions
| where tostring(Properties.error_code) == 'CONFIG_ERROR'
| summarize occurrences = count() by AppRoleName
'''
  }
  {
    name: 'sh-event-publish-failed'
    severity: 2
    description: 'EVENT_PUBLISH_FAILED: the outbox relay could not publish to Service Bus.'
    frequency: 'PT5M'
    window: 'PT5M'
    dimensions: [ 'AppRoleName' ]
    query: '''
union AppTraces, AppExceptions
| where tostring(Properties.error_code) == 'EVENT_PUBLISH_FAILED' or Message == 'event.publish_failed'
| summarize occurrences = count() by AppRoleName
'''
  }
  {
    name: 'sh-dependency-errors-sustained'
    severity: 3
    description: 'Sustained dependency/LLM/approval errors (error taxonomy codes "alert if sustained").'
    frequency: 'PT5M'
    window: 'PT15M'
    dimensions: [ 'error_code', 'AppRoleName' ]
    query: '''
union AppTraces, AppExceptions
| extend error_code = tostring(Properties.error_code)
| where error_code in ('DEP_TIMEOUT', 'DEP_UNAVAILABLE', 'DB_ERROR', 'LLM_RATE_LIMIT', 'LLM_TIMEOUT', 'APPROVAL_EXPIRED')
| summarize occurrences = count() by error_code, AppRoleName
| where occurrences > 20
'''
  }
]

// Without Service Bus (platform broker as a container app) the two metric alerts above have no source, so the same
// rules run as log alerts on the gauges the broker container app publishes (devplatform/broker/main.py, every 30 s,
// dims topic + subscription): sh.broker.dead_letters and sh.broker.oldest_age_s.
var brokerAlerts = empty(serviceBusId) ? [
  {
    name: 'sh-dead-letter-aged'
    severity: 2
    description: 'Dead-letter messages present on a subscription for 15 minutes (platform broker gauge sh.broker.dead_letters; replaces the Service Bus metric alert).'
    frequency: 'PT5M'
    window: 'PT15M'
    dimensions: [ 'topic', 'subscription' ]
    query: '''
AppMetrics
| where Name == 'sh.broker.dead_letters'
| extend topic = tostring(Properties.topic), subscription = tostring(Properties.subscription)
| summarize lowest = min(Min), samples = count() by topic, subscription
| where samples >= 10 and lowest > 0
'''
  }
  {
    name: 'sh-event-backlog-critical'
    severity: 2
    description: 'Event backlog: oldest active message older than 2 minutes on lab/EMR/pharmacy topics (platform broker gauge sh.broker.oldest_age_s; replaces the Service Bus metric alert).'
    frequency: 'PT1M'
    window: 'PT5M'
    dimensions: [ 'topic', 'subscription' ]
    query: '''
AppMetrics
| where Name == 'sh.broker.oldest_age_s'
| extend topic = tostring(Properties.topic), subscription = tostring(Properties.subscription)
| where topic in ('lab-events', 'emr-events', 'pharmacy-events')
| summarize arg_max(TimeGenerated, Max) by topic, subscription
| where Max > 120
| project topic, subscription, oldest_age_s = Max
'''
  }
] : []

resource logRules 'Microsoft.Insights/scheduledQueryRules@2023-03-15-preview' = [for a in concat(logAlerts, brokerAlerts): {
  name: a.name
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: a.name
    description: '${a.description} Runbook: ${runbookBaseUrl}#${a.name}'
    severity: a.severity
    enabled: true
    scopes: [ workspaceId ]
    evaluationFrequency: a.frequency
    windowSize: a.window
    criteria: {
      allOf: [ {
        query: a.query
        timeAggregation: 'Count'
        operator: 'GreaterThan'
        threshold: 0
        dimensions: [for d in a.dimensions: { name: d, operator: 'Include', values: [ '*' ] }]
        failingPeriods: { numberOfEvaluationPeriods: 1, minFailingPeriodsToAlert: 1 }
      } ]
    }
    autoMitigate: true
    skipQueryValidation: true // tables such as AppMetrics appear only after the first telemetry arrives
    actions: union(actions, { customProperties: { runbook: '${runbookBaseUrl}#${a.name}', appInsights: appInsightsName } })
  }
}]

output logAlertNames array = [for a in concat(logAlerts, brokerAlerts): a.name]
