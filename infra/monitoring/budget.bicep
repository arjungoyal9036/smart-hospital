// Monthly cost budget for the resource group (spec 7.7 "Token or cost budget", 7.9 cost controls):
// notifications at 80% and 100% of actual spend and at 100% of forecast spend.
param name string = 'budget-smarthospital'
@description('Monthly amount in the billing currency.')
param amount int
@description('First day of the current month, yyyy-MM-01.')
param startDate string
param actionGroupId string
param contactEmails array

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: name
  properties: {
    category: 'Cost'
    amount: amount
    timeGrain: 'Monthly'
    timePeriod: { startDate: startDate }
    notifications: {
      actual80: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: contactEmails
        contactGroups: [ actionGroupId ]
      }
      actual100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Actual'
        contactEmails: contactEmails
        contactGroups: [ actionGroupId ]
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: contactEmails
        contactGroups: [ actionGroupId ]
      }
    }
  }
}

output id string = budget.id
