// Smart Hospital Platform - Azure environment (resource-group scope).
//
// Two-stage deployment (see infra/scripts/deploy.sh):
//   1. deployApps=false : foundation (monitoring, ACR, Key Vault, PostgreSQL, Service Bus, Storage,
//                         Azure OpenAI, AI Search, APIM, identities, RBAC, workbooks, query pack, budget)
//   2. az acr build      : images tagged with the git sha
//   3. deployApps=true   : every container app + alert rules and availability tests
targetScope = 'resourceGroup'

@description('Azure region for most resources.')
param location string = resourceGroup().location
@description('Region for Azure OpenAI (model availability differs per region).')
param aiLocation string = location
param environmentName string = 'dev'
@description('Deploy container apps + alerts (requires images in ACR).')
param deployApps bool = false
@description('Use Azure Service Bus for events. false = run the platform broker (devplatform/broker) as an internal container app instead, for subscriptions where Microsoft.ServiceBus is not registered.')
param useServiceBus bool = true
@description('Front the gateway with Azure API Management. false = the gateway container app is the public entry point (it already validates JWTs, routes and rate-limits).')
param useApim bool = true
@description('Image tag (git sha) used when deployApps=true.')
param imageTag string = 'latest'

param pgAdminLogin string = 'pgadmin'
@secure()
param pgAdminPassword string
@secure()
param jwtSecret string
@secure()
param patientRefHmacKey string

param deployerPrincipalId string = ''
@allowed([ 'User', 'ServicePrincipal', 'Group' ])
param deployerPrincipalType string = 'User'

param apimPublisherEmail string
param apimPublisherName string = 'CityCare Smart Hospital (training)'
@description('Browser origin allowed by the APIM CORS policy.')
param corsOrigin string = '*'

param alertEmail string
@description('Optional Teams/Slack incoming webhook for the action group.')
param alertWebhookUrl string = ''
@description('Monthly cost budget in the billing currency.')
param monthlyBudget int = 150
param budgetStartDate string = utcNow('yyyy-MM-01')
param dailyTokenBudget int = 200000
param maxTokensPerRequest int = 2000
param approvalTimeoutMin int = 15
param foundryProjectEndpoint string = ''
param foundryAgentId string = ''
@description('Base URL used in alert descriptions to link the runbook (e.g. GitHub blob URL of the repo).')
param runbookBaseUrl string = 'https://github.com/your-org/smart-hospital/blob/main/monitoring/runbook.md'

var tags = {
  project: 'smart-hospital'
  environment: environmentName
  data: 'synthetic-only'
}
var suffix = take(uniqueString(resourceGroup().id), 6)
var names = {
  law: 'law-smarthospital'
  appi: 'appi-smarthospital'
  acr: 'acrsmarthosp${suffix}'
  cae: 'cae-smarthospital'
  pg: 'pg-smarthosp-${suffix}'
  sb: 'sb-smarthosp-${suffix}'
  st: 'stsmarthosp${suffix}'
  kv: 'kv-smarthosp-${suffix}'
  aoai: 'aoai-smarthosp-${suffix}'
  search: 'srch-smarthosp-${suffix}'
  apim: 'apim-smarthosp-${suffix}'
}

// ---------------------------------------------------------------- catalogue of deployables
var services = [
  { folder: 'identity', name: 'identity-service', api: 'identity' }
  { folder: 'patient', name: 'patient-service', api: 'patient' }
  { folder: 'doctor_staff', name: 'doctor-staff-service', api: 'doctor-staff' }
  { folder: 'appointment', name: 'appointment-service', api: 'appointment' }
  { folder: 'emr', name: 'emr-service', api: 'emr' }
  { folder: 'lab', name: 'lab-service', api: 'lab' }
  { folder: 'pharmacy', name: 'pharmacy-service', api: 'pharmacy' }
  { folder: 'billing', name: 'billing-service', api: 'billing' }
  { folder: 'bed_ward', name: 'bed-ward-service', api: 'bed-ward' }
  { folder: 'notification', name: 'notification-service', api: 'notification' }
]
var agents = [
  { folder: 'orchestrator', name: 'orchestrator-agent' }
  { folder: 'concierge', name: 'concierge-agent' }
  { folder: 'triage', name: 'triage-agent' }
  { folder: 'clinical_docs', name: 'clinical-docs-agent' }
  { folder: 'lab_results', name: 'lab-results-agent' }
  { folder: 'pharmacy_safety', name: 'pharmacy-safety-agent' }
  { folder: 'billing_insurance', name: 'billing-insurance-agent' }
  { folder: 'operations', name: 'operations-agent' }
]

var serviceApps = map(services, s => {
  name: s.name
  db: s.folder
  ai: false
  external: false
  minReplicas: 1
  maxReplicas: s.folder == 'appointment' ? 5 : 3
  httpConcurrency: s.folder == 'appointment' ? 30 : 0
  sbScale: useServiceBus && s.folder == 'lab' ? { namespace: names.sb, topic: 'emr-events', subscription: 'lab-service', messageCount: 10 } : {}
  cpu: '0.5'
  memory: '1Gi'
})
var agentApps = map(agents, a => {
  name: a.name
  db: 'agents'
  ai: true
  external: false
  minReplicas: 1
  // orchestrator: the LangGraph checkpointer is a SQLite file inside the replica, so a run paused at interrupt()
  // (pending approval) can only resume on the replica that checkpointed it. Keep exactly one replica until the
  // checkpointer moves to PostgreSQL (langgraph-checkpoint-postgres on the agents database).
  maxReplicas: a.folder == 'orchestrator' ? 1 : 3
  httpConcurrency: 10 // LLM calls are slow: scale on low concurrency
  sbScale: {}
  cpu: '0.5'
  memory: '1Gi'
})
var edgeApps = [
  {
    name: 'gateway'
    db: ''
    ai: false
    external: true // the only external ingress (APIM backend + web UI)
    minReplicas: 1
    maxReplicas: 5
    httpConcurrency: 50
    sbScale: {}
    cpu: '0.5'
    memory: '1Gi'
  }
  {
    name: 'mcp-servers'
    db: ''
    ai: true
    external: false
    minReplicas: 1
    maxReplicas: 3
    httpConcurrency: 20
    sbScale: {}
    cpu: '0.5'
    memory: '1Gi'
  }
]
// Service Bus fallback: the platform broker (same API the services use locally), one replica, internal only.
var brokerApps = useServiceBus ? [] : [
  {
    name: 'broker'
    db: ''
    ai: false
    external: false
    minReplicas: 1
    maxReplicas: 1 // state is in the replica (SQLite); never scale out
    httpConcurrency: 0
    sbScale: {}
    cpu: '0.5'
    memory: '1Gi'
  }
]
var apps = concat(serviceApps, agentApps, edgeApps, brokerApps)
var appNames = map(apps, a => a.name)
var databases = concat(map(services, s => s.folder), [ 'agents' ])

// ---------------------------------------------------------------- foundation
module obs 'modules/observability.bicep' = {
  name: 'observability'
  params: { location: location, workspaceName: names.law, appInsightsName: names.appi, tags: tags }
}

module acr 'modules/acr.bicep' = {
  name: 'acr'
  params: { location: location, name: names.acr, workspaceId: obs.outputs.workspaceId, tags: tags }
}

module pg 'modules/postgres.bicep' = {
  name: 'postgres'
  params: {
    location: location
    name: names.pg
    adminLogin: pgAdminLogin
    adminPassword: pgAdminPassword
    databases: databases
    workspaceId: obs.outputs.workspaceId
    tags: tags
  }
}

var pgFqdn = '${names.pg}.postgres.database.azure.com'
var databaseUrls = toObject(databases, d => 'db-url-${replace(d, '_', '-')}', d => 'postgresql+psycopg://${pgAdminLogin}:${pgAdminPassword}@${pgFqdn}:5432/${d}?sslmode=require')

module kv 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    location: location
    name: names.kv
    workspaceId: obs.outputs.workspaceId
    deployerPrincipalId: deployerPrincipalId
    deployerPrincipalType: deployerPrincipalType
    pgAdminPassword: pgAdminPassword
    jwtSecret: jwtSecret
    patientRefHmacKey: patientRefHmacKey
    appInsightsConnectionString: obs.outputs.appInsightsConnectionString
    databaseUrls: databaseUrls
    tags: tags
  }
}

var topology = loadJsonContent('../../events/topology.json')

module sb 'modules/servicebus.bicep' = if (useServiceBus) {
  name: 'servicebus'
  params: { location: location, name: names.sb, workspaceId: obs.outputs.workspaceId, topology: topology, tags: tags }
}

module st 'modules/storage.bicep' = {
  name: 'storage'
  params: { location: location, name: names.st, workspaceId: obs.outputs.workspaceId, tags: tags }
}

module ai 'modules/ai.bicep' = {
  name: 'ai'
  params: {
    location: aiLocation
    openAiName: names.aoai
    searchName: names.search
    workspaceId: obs.outputs.workspaceId
    tags: tags
  }
}

module apim 'modules/apim.bicep' = if (useApim) {
  name: 'apim'
  params: {
    location: location
    name: names.apim
    publisherEmail: apimPublisherEmail
    publisherName: apimPublisherName
    appInsightsId: obs.outputs.appInsightsId
    workspaceId: obs.outputs.workspaceId
    tags: tags
  }
}

module cae 'modules/containerapps-env.bicep' = {
  name: 'containerapps-env'
  params: {
    location: location
    name: names.cae
    workspaceName: obs.outputs.workspaceName
    tags: tags
  }
}

module ids 'modules/identities.bicep' = {
  name: 'identities'
  params: { location: location, appNames: appNames, tags: tags }
}

// Topology -> Service Bus RBAC: producers send to their topic, subscribers receive from it.
var senders = map(items(topology.topics), t => { app: t.value.producer, topic: t.key })
var receivers = flatten(map(items(topology.topics), t => map(items(t.value.subscriptions), s => { app: s.key, topic: t.key })))

module rbac 'modules/rbac.bicep' = {
  name: 'rbac'
  params: {
    acrName: acr.outputs.name
    keyVaultName: kv.outputs.name
    serviceBusName: useServiceBus ? sb!.outputs.name : ''
    storageName: st.outputs.name
    openAiName: ai.outputs.openAiName
    searchName: ai.outputs.searchName
    apimPrincipalId: useApim ? apim!.outputs.principalId : ''
    allApps: appNames
    senders: useServiceBus ? senders : []
    receivers: useServiceBus ? receivers : []
    scalers: useServiceBus ? [ { app: 'lab-service', topic: 'emr-events' } ] : []
    blobWriters: [ 'billing-service', 'emr-service', 'lab-service', 'clinical-docs-agent' ]
    aiApps: concat(map(agents, a => a.name), [ 'mcp-servers' ])
  }
  dependsOn: [ ids ]
}

module apimApis 'modules/apim-apis.bicep' = if (useApim) {
  name: 'apim-apis'
  params: {
    apimName: useApim ? apim!.outputs.name : ''
    keyVaultUri: kv.outputs.uri
    gatewayBackendUrl: 'https://gateway.${cae.outputs.defaultDomain}'
    corsOrigin: corsOrigin
    apis: concat(
      map(services, s => { name: s.api, displayName: s.name, path: s.api }),
      [
        { name: 'agents', displayName: 'agents (orchestrator chat, approvals)', path: 'agents' }
        { name: 'app', displayName: 'web UI (served by gateway)', path: 'app' }
      ]
    )
  }
  dependsOn: [ rbac ] // APIM identity must be able to read the Key Vault secret first
}

// ---------------------------------------------------------------- monitoring (no app dependency)
module actionGroup '../monitoring/action-group.bicep' = {
  name: 'action-group'
  params: { email: alertEmail, webhookUrl: alertWebhookUrl, tags: tags }
}

module budget '../monitoring/budget.bicep' = {
  name: 'budget'
  params: {
    amount: monthlyBudget
    startDate: budgetStartDate
    actionGroupId: actionGroup.outputs.id
    contactEmails: [ alertEmail ]
  }
}

module workbooks '../monitoring/workbooks/deploy-workbooks.bicep' = {
  name: 'workbooks'
  params: { location: location, workspaceId: obs.outputs.workspaceId }
}

module queryPack '../../monitoring/queries/querypack.bicep' = {
  name: 'querypack'
  params: { location: location }
}

// ---------------------------------------------------------------- container apps
var urlEnv = concat(
  map(services, s => { name: '${toUpper(s.folder)}_URL', value: 'http://${s.name}' }),
  [ { name: 'MCP_URL', value: 'http://mcp-servers' } ],
  map(agents, a => { name: 'A2A_${toUpper(a.folder)}_URL', value: 'http://${a.name}' })
)
var baseEnv = [
  { name: 'LOG_LEVEL', value: 'INFO' }
  { name: 'EVENT_BUS', value: useServiceBus ? 'servicebus' : 'local' }
  { name: 'SERVICEBUS_NAMESPACE', value: useServiceBus ? '${names.sb}.servicebus.windows.net' : '' }
  { name: 'BROKER_URL', value: 'http://broker' }
  { name: 'JWT_ISSUER', value: 'citycare-identity' }
  { name: 'JWT_AUDIENCE', value: 'smart-hospital' }
  { name: 'STORAGE_ACCOUNT_URL', value: 'https://${names.st}.blob.${environment().suffixes.storage}' }
  { name: 'INVOICE_CONTAINER', value: 'invoices' }
]
var aiEnv = [
  { name: 'AOAI_ENDPOINT', value: 'https://${names.aoai}.openai.azure.com/' }
  { name: 'CHAT_DEPLOYMENT', value: 'chat' }
  { name: 'EMBED_DEPLOYMENT', value: 'embed' }
  { name: 'SEARCH_ENDPOINT', value: 'https://${names.search}.search.windows.net' }
  { name: 'SEARCH_INDEX', value: 'kb-smarthospital' }
  { name: 'FOUNDRY_PROJECT_ENDPOINT', value: foundryProjectEndpoint }
  { name: 'FOUNDRY_AGENT_ID', value: foundryAgentId }
  { name: 'MAX_TOKENS_PER_REQUEST', value: string(maxTokensPerRequest) }
  { name: 'DAILY_TOKEN_BUDGET', value: string(dailyTokenBudget) }
  { name: 'APPROVAL_TIMEOUT_MIN', value: string(approvalTimeoutMin) }
]
var commonSecrets = [
  { name: 'appinsights-cs', kvSecret: 'appinsights-connection-string', envName: 'APPLICATIONINSIGHTS_CONNECTION_STRING' }
  { name: 'jwt-secret', kvSecret: 'jwt-secret', envName: 'JWT_SECRET' }
  { name: 'patient-ref-hmac-key', kvSecret: 'patient-ref-hmac-key', envName: 'PATIENT_REF_HMAC_KEY' }
]

module containerApps 'modules/containerapp.bicep' = [for (a, i) in apps: if (deployApps) {
  name: 'app-${a.name}'
  params: {
    location: location
    name: a.name
    environmentId: cae.outputs.id
    acrLoginServer: acr.outputs.loginServer
    image: '${acr.outputs.loginServer}/${a.name}:${imageTag}'
    identityId: ids.outputs.identities[i].id
    identityClientId: ids.outputs.identities[i].clientId
    keyVaultUri: kv.outputs.uri
    externalIngress: a.external
    cpu: a.cpu
    memory: a.memory
    minReplicas: a.minReplicas
    maxReplicas: a.maxReplicas
    httpConcurrency: a.httpConcurrency
    serviceBusScale: a.sbScale
    env: concat(
      [
        { name: 'SERVICE_NAME', value: a.name }
        { name: 'OTEL_SERVICE_NAME', value: a.name }
      ],
      baseEnv,
      urlEnv,
      a.ai ? aiEnv : []
    )
    kvSecrets: concat(
      commonSecrets,
      empty(a.db) ? [] : [ { name: 'db-url', kvSecret: 'db-url-${replace(a.db, '_', '-')}', envName: 'DATABASE_URL' } ]
    )
    tags: tags
  }
  dependsOn: [ rbac ] // AcrPull + Key Vault Secrets User must exist before the first revision
}]

module alerts '../monitoring/alerts.bicep' = if (deployApps) {
  name: 'alerts'
  params: {
    location: location
    workspaceId: obs.outputs.workspaceId
    appInsightsId: obs.outputs.appInsightsId
    actionGroupId: actionGroup.outputs.id
    serviceBusId: useServiceBus ? sb!.outputs.id : ''
    containerAppNames: appNames
    gatewayHealthUrl: 'https://gateway.${cae.outputs.defaultDomain}/health'
    // Anonymous synthetic route on the gateway (readiness of appointment + doctor-staff); /api/appointment/slots needs a
    // JWT and a web test cannot mint one. Through APIM it is published by the anonymous `app` API (/app/* -> gateway /).
    searchSlotsUrl: useApim ? '${apim!.outputs.gatewayUrl}/app/synthetic/search-slots' : 'https://gateway.${cae.outputs.defaultDomain}/synthetic/search-slots'
    dailyTokenBudget: dailyTokenBudget
    runbookBaseUrl: runbookBaseUrl
  }
  dependsOn: [ containerApps ]
}

// ---------------------------------------------------------------- outputs (consumed by deploy scripts / CI)
output resourceGroup string = resourceGroup().name
output acrName string = acr.outputs.name
output acrLoginServer string = acr.outputs.loginServer
output keyVaultName string = kv.outputs.name
output serviceBusNamespace string = useServiceBus ? sb!.outputs.fqdn : 'broker (container app; Service Bus not used)'
output postgresServer string = pg.outputs.name
output containerAppsEnvironment string = cae.outputs.name
output gatewayUrl string = 'https://gateway.${cae.outputs.defaultDomain}'
output apimUrl string = useApim ? apim!.outputs.gatewayUrl : ''
output appInsightsName string = obs.outputs.appInsightsName
output workspaceName string = obs.outputs.workspaceName
output openAiEndpoint string = ai.outputs.openAiEndpoint
output searchEndpoint string = ai.outputs.searchEndpoint
output appNames array = appNames
