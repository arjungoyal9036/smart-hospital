// Deploys the Smart Hospital Log Analytics query pack (spec 7.10 reference queries + our own).
// Usage: az deployment group create -g <rg> -f monitoring/queries/querypack.bicep
// Each query body is loaded from the .kql file next to this template, so the files stay the source of truth.

@description('Azure region for the query pack.')
param location string = resourceGroup().location

@description('Name of the Log Analytics query pack.')
param queryPackName string = 'qp-smarthospital'

@description('Tags applied to the query pack.')
param tags object = {
  workload: 'smart-hospital'
  component: 'monitoring'
}

var queries = [
  {
    key: '01-failure-rate-per-service'
    displayName: 'SH 01 Failure rate per service'
    description: 'Spec 7.10 reference query 1. Share of failed requests per service (cloud role) in 15-minute bins.'
    category: 'applications'
    body: loadTextContent('01-failure-rate-per-service.kql')
  }
  {
    key: '02-p95-latency-by-operation'
    displayName: 'SH 02 p95 latency by operation'
    description: 'Spec 7.10 reference query 2. The 15 slowest operations (p95) across all services.'
    category: 'applications'
    body: loadTextContent('02-p95-latency-by-operation.kql')
  }
  {
    key: '03-follow-business-flow'
    displayName: 'SH 03 Follow one business flow across services'
    description: 'Spec 7.10 reference query 3. All log lines for one correlation id, in order. Change the id.'
    category: 'applications'
    body: loadTextContent('03-follow-business-flow.kql')
  }
  {
    key: '04-agent-runs-blocks-approvals'
    displayName: 'SH 04 Agent runs, blocks and approvals'
    description: 'Spec 7.10 reference query 4. Hourly totals of agent runs, guardrail blocks and approvals per agent.'
    category: 'monitor'
    body: loadTextContent('04-agent-runs-blocks-approvals.kql')
  }
  {
    key: '05-forbidden-access-by-role'
    displayName: 'SH 05 Forbidden access attempts by role'
    description: 'Spec 7.10 reference query 5. access.denied (403) events by caller role and service, last 24h.'
    category: 'security'
    body: loadTextContent('05-forbidden-access-by-role.kql')
  }
  {
    key: '06-servicebus-dead-letter'
    displayName: 'SH 06 Service Bus dead-letter messages'
    description: 'Spec 7.10 reference query 6. Namespace-level dead-letter count (platform metric via diagnostic settings).'
    category: 'monitor'
    body: loadTextContent('06-servicebus-dead-letter.kql')
  }
  {
    key: '07-slowest-endpoints'
    displayName: 'SH 07 Slowest endpoints'
    description: 'Top 20 HTTP endpoints by p95 latency with p50/p99, volume and failure share (excludes health probes).'
    category: 'applications'
    body: loadTextContent('07-slowest-endpoints.kql')
  }
  {
    key: '08-saga-admission-discharge-invoice'
    displayName: 'SH 08 Saga progress - admission to discharge to invoice'
    description: 'For each business flow (correlation_id) show which saga step it reached and how long each hop took.'
    category: 'monitor'
    body: loadTextContent('08-saga-admission-discharge-invoice.kql')
  }
  {
    key: '09-approvals-waiting'
    displayName: 'SH 09 Approvals waiting for a human'
    description: 'Approval requests with no decision yet, oldest first, with how long they have been waiting.'
    category: 'monitor'
    body: loadTextContent('09-approvals-waiting.kql')
  }
  {
    key: '10-dead-letter-by-event-type'
    displayName: 'SH 10 Dead-lettered events by event type and consumer'
    description: 'Which event types and consuming services are dead-lettering (app metric + dead-letter logs with error codes).'
    category: 'monitor'
    body: loadTextContent('10-dead-letter-by-event-type.kql')
  }
  {
    key: '11-critical-lab-ack-time'
    displayName: 'SH 11 Critical lab alert acknowledgement time'
    description: 'Time from CriticalLabValueDetected to doctor acknowledgement per flow; flags late (> 15 min) or open alerts.'
    category: 'monitor'
    body: loadTextContent('11-critical-lab-ack-time.kql')
  }
  {
    key: '12-token-cost-per-agent-per-day'
    displayName: 'SH 12 Token use and estimated cost per agent per day'
    description: 'sh.llm.tokens by agent, deployment and kind with estimated USD cost (gpt-5-mini list price; adjust).'
    category: 'monitor'
    body: loadTextContent('12-token-cost-per-agent-per-day.kql')
  }
  {
    key: '13-guardrail-blocks-by-rule'
    displayName: 'SH 13 Guardrail blocks by rule'
    description: 'Which safety rules fire, for which agent, per hour; compare with the 24h hourly baseline.'
    category: 'monitor'
    body: loadTextContent('13-guardrail-blocks-by-rule.kql')
  }
  {
    key: '14-after-hours-restricted-access'
    displayName: 'SH 14 After-hours access to restricted records'
    description: 'Audit events (audit=true) outside 08:00-20:00 IST, by role, service and operation. No identities shown.'
    category: 'security'
    body: loadTextContent('14-after-hours-restricted-access.kql')
  }
  {
    key: '15-outbox-backlog'
    displayName: 'SH 15 Outbox backlog per service'
    description: 'Unsent outbox rows (gauge sh.outbox.pending) and publish vs consume rate, to spot a stuck relay.'
    category: 'monitor'
    body: loadTextContent('15-outbox-backlog.kql')
  }
  {
    key: '16-availability'
    displayName: 'SH 16 Availability tests by test and location'
    description: 'Success rate and duration of the gateway /health and synthetic search-slots tests from each location.'
    category: 'applications'
    body: loadTextContent('16-availability.kql')
  }
  {
    key: '17-error-codes-by-service'
    displayName: 'SH 17 Error codes by service and operation'
    description: 'Error taxonomy (spec 7.9) counts from logs and exceptions - answers \'what failed, where and why\'.'
    category: 'applications'
    body: loadTextContent('17-error-codes-by-service.kql')
  }
  {
    key: '18-rag-empty-results'
    displayName: 'SH 18 RAG retrieval latency and empty-result rate'
    description: 'rag.retrieve spans per agent: p50/p95 latency and share of retrievals with zero hits.'
    category: 'monitor'
    body: loadTextContent('18-rag-empty-results.kql')
  }
]

resource queryPack 'Microsoft.OperationalInsights/queryPacks@2019-09-01' = {
  name: queryPackName
  location: location
  tags: tags
  properties: {}
}

resource packQueries 'Microsoft.OperationalInsights/queryPacks/queries@2019-09-01' = [for q in queries: {
  parent: queryPack
  name: guid(queryPack.id, q.key)
  properties: {
    displayName: q.displayName
    description: q.description
    body: q.body
    related: {
      categories: [
        q.category
      ]
      resourceTypes: [
        'microsoft.operationalinsights/workspaces'
        'microsoft.insights/components'
      ]
    }
    tags: {
      labels: [
        'smart-hospital'
        q.key
      ]
    }
  }
}]

output queryPackId string = queryPack.id
output queryCount int = length(queries)
