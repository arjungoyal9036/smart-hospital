// One APIM API per business service (+ agents and the web UI), all routed to the gateway
// container app, which forwards to the internal services. See infra/apim/apis.md.
param apimName string
param keyVaultUri string
@description('https://<gateway container app fqdn>')
param gatewayBackendUrl string
@description('Allowed browser origin for CORS (the web UI origin).')
param corsOrigin string
param apis array

resource apim 'Microsoft.ApiManagement/service@2023-05-01-preview' existing = { name: apimName }

resource jwtKey 'Microsoft.ApiManagement/service/namedValues@2023-05-01-preview' = {
  parent: apim
  name: 'jwt-signing-key-b64'
  properties: {
    displayName: 'jwt-signing-key-b64'
    secret: true
    keyVault: { secretIdentifier: '${keyVaultUri}secrets/jwt-signing-key-b64' }
  }
}

resource corsOriginNv 'Microsoft.ApiManagement/service/namedValues@2023-05-01-preview' = {
  parent: apim
  name: 'cors-origin'
  properties: { displayName: 'cors-origin', value: corsOrigin, secret: false }
}

resource issuerNv 'Microsoft.ApiManagement/service/namedValues@2023-05-01-preview' = {
  parent: apim
  name: 'jwt-issuer'
  properties: { displayName: 'jwt-issuer', value: 'citycare-identity', secret: false }
}

resource audienceNv 'Microsoft.ApiManagement/service/namedValues@2023-05-01-preview' = {
  parent: apim
  name: 'jwt-audience'
  properties: { displayName: 'jwt-audience', value: 'smart-hospital', secret: false }
}

resource globalPolicy 'Microsoft.ApiManagement/service/policies@2023-05-01-preview' = {
  parent: apim
  name: 'policy'
  properties: {
    format: 'rawxml'
    value: loadTextContent('../../apim/policies/global.xml')
  }
  dependsOn: [ jwtKey, corsOriginNv, issuerNv, audienceNv ]
}

resource apiRes 'Microsoft.ApiManagement/service/apis@2023-05-01-preview' = [for a in apis: {
  parent: apim
  name: a.name
  properties: {
    displayName: a.displayName
    path: a.path
    // APIM removes '/<api>'; the gateway serves '/api/<api>/<rest>' (-> <service>/v1/<rest>). The web UI is the gateway root.
    serviceUrl: a.name == 'app' ? gatewayBackendUrl : '${gatewayBackendUrl}/api/${a.name}'
    protocols: [ 'https' ]
    subscriptionRequired: false // callers authenticate with the identity-service JWT (validate-jwt)
    apiRevision: '1'
    isCurrent: true
  }
}]

var verbs = [ 'GET', 'POST', 'PUT', 'PATCH', 'DELETE' ]
var operations = flatten(map(apis, a => map(verbs, v => { api: a.name, verb: v })))

resource ops 'Microsoft.ApiManagement/service/apis/operations@2023-05-01-preview' = [for (o, i) in operations: {
  #disable-next-line use-parent-property
  name: '${apim.name}/${o.api}/${toLower(o.verb)}-all'
  properties: {
    displayName: '${o.verb} /*'
    method: o.verb
    urlTemplate: '/*'
  }
  dependsOn: [ apiRes ]
}]
