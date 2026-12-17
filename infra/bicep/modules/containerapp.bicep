// Generic container app: managed identity, Key Vault secret references, probes,
// cpu/memory, min/max replicas and HTTP / Service Bus (KEDA) scale rules.
param location string
param name string
param environmentId string
param acrLoginServer string
param image string
param identityId string
param identityClientId string
param keyVaultUri string
param externalIngress bool = false
param cpu string = '0.5'
param memory string = '1Gi'
param minReplicas int = 1
param maxReplicas int = 3
@description('HTTP concurrency scale rule threshold; 0 disables the HTTP rule.')
param httpConcurrency int = 0
@description('Optional Service Bus scale rule: { namespace, topic, subscription, messageCount }')
param serviceBusScale object = {}
@description('[{ name, value }] plain environment variables')
param env array
@description('[{ name (container app secret), kvSecret (Key Vault secret name), envName }]')
param kvSecrets array
param tags object = {}

var secretDefs = [for s in kvSecrets: {
  name: s.name
  keyVaultUrl: '${keyVaultUri}secrets/${s.kvSecret}'
  identity: identityId
}]
var secretEnv = [for s in kvSecrets: { name: s.envName, secretRef: s.name }]

var httpRule = httpConcurrency > 0 ? [ {
  name: 'http-concurrency'
  http: { metadata: { concurrentRequests: string(httpConcurrency) } }
} ] : []

var sbRule = empty(serviceBusScale) ? [] : [ {
  name: 'servicebus-backlog'
  custom: {
    type: 'azure-servicebus'
    metadata: {
      namespace: serviceBusScale.namespace
      topicName: serviceBusScale.topic
      subscriptionName: serviceBusScale.subscription
      messageCount: string(serviceBusScale.messageCount)
    }
    identity: identityId // KEDA authenticates with the app's managed identity (no SAS key)
  }
} ]

resource app 'Microsoft.App/containerApps@2024-10-02-preview' = {
  name: name
  location: location
  tags: union(tags, { 'azd-service-name': name })
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identityId}': {} }
  }
  properties: {
    environmentId: environmentId
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Multiple' // revision-based releases: deploy, test, shift traffic, roll back
      maxInactiveRevisions: 5
      ingress: {
        external: externalIngress
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
        traffic: [ { latestRevision: true, weight: 100 } ]
      }
      registries: [ { server: acrLoginServer, identity: identityId } ]
      secrets: secretDefs
    }
    template: {
      containers: [ {
        name: name
        image: image
        resources: { cpu: json(cpu), memory: memory }
        env: concat(env, secretEnv, [ { name: 'AZURE_CLIENT_ID', value: identityClientId } ])
        probes: [
          {
            type: 'Startup'
            httpGet: { path: '/health', port: 8000 }
            initialDelaySeconds: 3
            periodSeconds: 5
            failureThreshold: 24
          }
          {
            type: 'Liveness'
            httpGet: { path: '/health', port: 8000 }
            periodSeconds: 15
            timeoutSeconds: 3
            failureThreshold: 3
          }
          {
            type: 'Readiness'
            httpGet: { path: '/ready', port: 8000 }
            periodSeconds: 10
            timeoutSeconds: 3
            failureThreshold: 3
          }
        ]
      } ]
      scale: {
        minReplicas: minReplicas
        maxReplicas: maxReplicas
        rules: concat(httpRule, sbRule)
      }
    }
  }
}

output id string = app.id
output name string = app.name
output fqdn string = app.properties.configuration.ingress.fqdn
output latestRevision string = app.properties.latestRevisionName
