param location string = resourceGroup().location
param environmentId string
param apiImage string
param webImage string
param ollamaUrl string
param qdrantUrl string
@secure()
param qdrantKey string
@secure()
param databaseUrl string
@secure()
param redisUrl string
@secure()
param studioApiKey string
param studioOrigin string
param entraTenantId string = ''
param entraClientId string = ''
param googleClientId string = ''
param githubClientId string = ''
param linkedinClientId string = ''
param linkedinApiVersion string = ''
param wordpressClientId string = ''
@secure()
param integrationSecrets object
@secure()
param applicationInsightsConnectionString string

var supportedIntegrations = [
  { env: 'STUDIO_SSO_ENTRA_CLIENT_SECRET', ref: 'entra-client-secret' }
  { env: 'STUDIO_SSO_GOOGLE_CLIENT_SECRET', ref: 'google-client-secret' }
  { env: 'STUDIO_SSO_GITHUB_CLIENT_SECRET', ref: 'github-client-secret' }
  { env: 'STUDIO_LINKEDIN_OAUTH_CLIENT_SECRET', ref: 'linkedin-client-secret' }
  { env: 'STUDIO_WORDPRESS_OAUTH_CLIENT_SECRET', ref: 'wordpress-client-secret' }
  { env: 'STUDIO_PUBLISHING_KEY', ref: 'publishing-key' }
  { env: 'STUDIO_PROVIDER_KEY', ref: 'provider-key' }
]
var configuredIntegrations = filter(supportedIntegrations, entry => !empty(tryGet(integrationSecrets, entry.env) ?? ''))
var backendSecrets = concat([
  { name: 'database-url', value: databaseUrl }
  { name: 'redis-url', value: redisUrl }
  { name: 'qdrant-key', value: qdrantKey }
  { name: 'studio-key', value: studioApiKey }
  { name: 'insights', value: applicationInsightsConnectionString }
], map(configuredIntegrations, entry => { name: entry.ref, value: integrationSecrets[entry.env] }))
var backendEnv = concat([
  { name: 'STUDIO_MODE', value: 'production' }
  { name: 'STUDIO_DATABASE_URL', secretRef: 'database-url' }
  { name: 'STUDIO_REDIS_URL', secretRef: 'redis-url' }
  { name: 'STUDIO_QDRANT_URL', value: qdrantUrl }
  { name: 'STUDIO_QDRANT_KEY', secretRef: 'qdrant-key' }
  { name: 'STUDIO_OLLAMA_URL', value: ollamaUrl }
  { name: 'STUDIO_API_KEY', secretRef: 'studio-key' }
  { name: 'STUDIO_SSO_ORIGIN', value: studioOrigin }
  { name: 'STUDIO_SSO_ENTRA_TENANT_ID', value: entraTenantId }
  { name: 'STUDIO_SSO_ENTRA_CLIENT_ID', value: entraClientId }
  { name: 'STUDIO_SSO_GOOGLE_CLIENT_ID', value: googleClientId }
  { name: 'STUDIO_SSO_GITHUB_CLIENT_ID', value: githubClientId }
  { name: 'STUDIO_PUBLISHING_ORIGIN', value: studioOrigin }
  { name: 'STUDIO_LINKEDIN_OAUTH_CLIENT_ID', value: linkedinClientId }
  { name: 'STUDIO_LINKEDIN_VERSION', value: linkedinApiVersion }
  { name: 'STUDIO_WORDPRESS_OAUTH_CLIENT_ID', value: wordpressClientId }
  { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', secretRef: 'insights' }
], map(configuredIntegrations, entry => { name: entry.env, secretRef: entry.ref }))

resource api 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'content-studio-api'
  location: location
  properties: {
    managedEnvironmentId: environmentId
    configuration: {
      secrets: backendSecrets
      ingress: { external: false, targetPort: 8000, transport: 'http' }
    }
    template: {
      containers: [{ name: 'api', image: apiImage, env: backendEnv, resources: { cpu: json('0.5'), memory: '1Gi' } }]
      scale: { minReplicas: 1, maxReplicas: 3 }
    }
  }
}

var processes = [
  { name: 'worker', command: ['celery', '-A', 'worker.celery', 'worker', '--loglevel=INFO', '--concurrency=2'] }
  { name: 'scheduler', command: ['celery', '-A', 'worker.celery', 'beat', '--loglevel=INFO', '--schedule=/tmp/studio-beat'] }
]
resource background 'Microsoft.App/containerApps@2024-03-01' = [for process in processes: {
  name: 'content-studio-${process.name}'
  location: location
  dependsOn: [api]
  properties: {
    managedEnvironmentId: environmentId
    configuration: { secrets: backendSecrets, activeRevisionsMode: 'Single' }
    template: {
      containers: [{ name: process.name, image: apiImage, command: process.command, env: backendEnv, resources: { cpu: json('0.5'), memory: '1Gi' } }]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}]

resource web 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'content-studio-web'
  location: location
  properties: {
    managedEnvironmentId: environmentId
    configuration: {
      secrets: [{ name: 'studio-key', value: studioApiKey }]
      ingress: { external: true, targetPort: 3000, transport: 'http', allowInsecure: false }
    }
    template: {
      containers: [{
        name: 'web'
        image: webImage
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: [
          { name: 'STUDIO_MODE', value: 'production' }
          { name: 'STUDIO_API_URL', value: 'https://${api.properties.configuration.ingress.fqdn}' }
          { name: 'STUDIO_API_KEY', secretRef: 'studio-key' }
          { name: 'STUDIO_SSO_ORIGIN', value: studioOrigin }
        ]
      }]
      scale: { minReplicas: 1, maxReplicas: 3 }
    }
  }
}

output studioUrl string = 'https://${web.properties.configuration.ingress.fqdn}'
