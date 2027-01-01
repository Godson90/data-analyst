// Operator alerts: audit-chain verification (failed, stale) and a resource-group cost budget.
// Log source: the worker writes one JSON line per audit scan to stdout
// ({"event": "audit_verify", "ok": bool, "bad_seq": int|null, "head_seq": int, "interval_seconds": int}).
// Container Apps ships console logs to the workspace through the environment's diagnostic setting,
// into the resource-specific table ContainerAppConsoleLogs (column Log holds the line).
param location string
param tags object
param workspaceId string

@description('Naming base, e.g. saa-dev; the worker Container App is ca-<base>-worker.')
param base string

@description('Operator mailbox for alert and budget notifications.')
param alertEmail string

@description('Budget amount for the resource group per month.')
param budgetAmount int = 1000

@description('First day of a month (yyyy-MM-01). Explicit on purpose: a budget start date must stay the same on redeploy, so there is no date-based default.')
@minLength(10)
@maxLength(10)
param budgetStartDate string

@description('Worker audit scan interval; the stale alert fires after two missed intervals.')
@minValue(60)
param verifyIntervalSeconds int

var workerApp = 'ca-${base}-worker'
// Two intervals plus 15 minutes for Container Apps console-log ingestion delay.
var staleSeconds = 2 * verifyIntervalSeconds + 900

resource ag 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: 'ag-${base}'
  location: 'global'
  tags: tags
  properties: {
    groupShortName: take(replace('ag${base}', '-', ''), 12)
    enabled: true
    emailReceivers: [
      {
        name: 'operators'
        emailAddress: alertEmail
        useCommonAlertSchema: true
      }
    ]
  }
}

resource failedRule 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = {
  name: 'sqr-${base}-audit-verify-failed'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'audit chain verification failed'
    description: 'The worker reported ok=false from an audit hash-chain scan.'
    enabled: true
    severity: 1
    evaluationFrequency: 'PT5M'
    windowSize: 'PT15M'
    muteActionsDuration: 'PT1H'
    // The table exists only once Container Apps logs arrive (Task 14); skip create-time validation.
    skipQueryValidation: true
    scopes: [workspaceId]
    autoMitigate: false
    criteria: {
      allOf: [
        {
          query: 'ContainerAppConsoleLogs | where ContainerAppName startswith "${workerApp}" | extend e = parse_json(Log) | where e.event == "audit_verify" and e.ok == false'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    actions: {
      actionGroups: [ag.id]
    }
  }
}

resource staleRule 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = {
  name: 'sqr-${base}-audit-verify-stale'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'audit chain verification stale'
    description: 'No audit_verify event from the worker in two intervals plus an ingestion allowance.'
    enabled: true
    severity: 2
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    // The query looks back two intervals; the rule window stays at the 5-minute cadence.
    overrideQueryTimeRange: 'PT${staleSeconds}S'
    skipQueryValidation: true
    scopes: [workspaceId]
    autoMitigate: true
    criteria: {
      allOf: [
        {
          // summarize without a by-clause always yields one row, so zero events gives n == 0.
          query: 'ContainerAppConsoleLogs | where TimeGenerated > ago(${staleSeconds}s) | where ContainerAppName startswith "${workerApp}" | extend e = parse_json(Log) | where e.event == "audit_verify" | summarize n = count() | where n == 0'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    actions: {
      actionGroups: [ag.id]
    }
  }
}

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: 'budget-${base}'
  properties: {
    category: 'Cost'
    amount: budgetAmount
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: '${budgetStartDate}T00:00:00Z'
    }
    notifications: {
      actual80: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: [alertEmail]
      }
      actual100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Actual'
        contactEmails: [alertEmail]
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: [alertEmail]
      }
    }
  }
}
