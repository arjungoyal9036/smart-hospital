# Azure deployment: readiness and attempt log

The platform is built to deploy to Azure from scripts (`infra/scripts/deploy.sh`, `deploy.ps1`, `ci/github-workflows/` (GitHub Actions workflows; see its README)).
This page records what was verified against the real training subscription and why the live deployment could not be
completed there. Everything else in the submission was run on the local stack described in the README.

## What is verified
| Check | Result |
|---|---|
| Bicep compiles (`az bicep build --file infra/bicep/main.bicep`) | exit 0, **no warnings** |
| Template validation against the real subscription (`az deployment group validate`, foundation stage) | **Succeeded** |
| Foundation deployment, first attempt (17 Dec 2026, 14:58 UTC) | Log Analytics + Application Insights, Container Registry, Key Vault, Storage, Container Apps environment, managed identities, action group, budget, workbooks and query pack **all provisioned successfully**; PostgreSQL was provisioning |
| Image build context | 12 MB per image (`.dockerignore` excludes local data) |

## What blocked the live deployment
1. **Permissions.** The training account is Owner of one shared resource group (`Sample`) only. It cannot create a
   resource group or register resource providers (subscription scope).
2. **Resource providers not registered.** `Microsoft.ServiceBus` and `Microsoft.ApiManagement` are not registered on
   the subscription, so both modules failed with `MissingSubscriptionRegistration`.
3. **Model retirement.** `gpt-4o-mini` (2024-07-18) is in *deprecating* state and Azure refuses new deployments
   (`ServiceModelDeprecating`). Fixed: the Bicep now deploys **gpt-5-mini (2025-08-07, GlobalStandard)** and the agents
   call it with `reasoning_effort=minimal` and `max_completion_tokens` (see `agents/shared/llm.py`).
4. **The shared group was cleaned up by its administrator.** At 15:02 UTC the deployment was cancelled and the
   subscription administrator's account deleted the new identities, role assignments and Key Vault (activity log
   correlation id `eac1e8a8-6d93-4ac1-b2da-835ee0c8aec6`). Shortly after, the whole `Sample` group went into the
   *Deleting* state, which removed the only scope the account could deploy to. No further attempts were made.

## Changes made so the platform deploys on a restricted subscription
- `useServiceBus` / `useApim` parameters in `infra/bicep/main.bicep`. `deploy.sh` detects whether the providers are
  registered and sets them automatically (override with `USE_SERVICEBUS` / `USE_APIM`).
  - Without Service Bus the platform broker (`devplatform/broker`, the same API the services use locally) runs as an
    internal single-replica container app (`EVENT_BUS=local`, `BROKER_URL=http://broker`), and the two Service Bus
    metric alerts are replaced by equivalent log alerts (`sh-dead-letter-aged`, `sh-event-backlog-critical`).
  - Without API Management the gateway container app is the public entry point (it already validates JWTs, routes
    and rate-limits); the synthetic availability test targets the gateway.
- `deploy.sh` deploys into an existing group without changing its tags or region, and works outside git.
- `destroy.sh` refuses to delete a group that `deploy.sh` did not create (tag `project=smart-hospital`) or that holds
  other teams' resources, so it can never wipe a shared group.

## To complete the deployment (needs a subscription administrator)
```bash
az provider register -n Microsoft.ApiManagement
az provider register -n Microsoft.ServiceBus
az group create -n rg-smarthospital-dev -l centralindia --tags project=smart-hospital
# grant the team Owner on rg-smarthospital-dev, then:
RG=rg-smarthospital-dev ./infra/scripts/deploy.sh
```
That run also completes test T10 (deployment pipeline on a clean resource group, then `smoke-test.sh`).
