# Runbook: deploy the hosted pilot (Azure commercial, synthetic data only)

**You do every step in this runbook.** Claude never signs in to Azure, Entra, GitHub or your DNS provider, never runs `az deployment`
and never starts the deploy workflow. Nothing in `infra/` has been deployed. Every Azure change, role assignment, DNS record and
spend below is yours to approve and run. All data in the pilot is synthetic; do not load real contracts, vendor or personal data.

What you get: a hub-and-spoke network in `eastus` with one public entry (Application Gateway WAF_v2), an internal Container Apps
environment (web, api, worker, three tool servers, two manual jobs), PostgreSQL, Key Vault, storage and a private-only log
workspace. See `infra/README.md` for the modules and `docs/system-boundary.md` for the data flow.

Placeholders in angle brackets (`<tenant-id>`, `<subscription-id>` and so on) are yours to fill in. Never paste a secret, a token or a
PFX into a chat, a ticket or a file in the repo.

## 0. Before you start

- You can create app registrations, and on the resource group you can create a custom role definition and role assignments: that is
  **Owner** or **User Access Administrator** on the resource group (step 2c creates the custom role; Contributor is not enough).
- You have: Azure CLI (`az`), GitHub CLI (`gh`, signed in), `openssl`, and for the daily stop and start PowerShell 7 (`pwsh`) with the
  `Az.Network` module (`Install-Module Az.Network -Scope CurrentUser`).
- The branch with this work is merged to `main` and CI's `images-publish` job has run on `main`. The deploy workflow looks for
  `ghcr.io/godson90/data-analyst-<target>:sha-<commit>` for `api`, `worker`, `mcp-ledger`, `mcp-vendor`, `mcp-docs`, `jobs` and `web`,
  and verifies each image's build attestation from `ci.yml` for that commit. That job has never run yet, so the first deploy
  comes after the merge. Without those images the plan job fails with "no valid digest". Step 1b makes the packages public.
- You have an existing Foundry resource with Claude deployments (one per agent role), a certificate for your own subdomain, and a
  Microsoft Entra tenant with the two app registrations from `docs/entra-app-registration.md`.
- The pilot shows **no original invoice files**: document viewing is dev-only. Agents still read the extracted text from Postgres.
  Blob-backed document storage comes with Plan C's pilot kit.

Shell variables used below (set them once in your terminal):

```
export SUB=<subscription-id>
export TENANT=<tenant-id>
export RG=<resource-group-name>
export LOC=eastus
export REPO=Godson90/data-analyst
```

## 1. Approve the monthly cost, pick the subscription and the resource group

Estimates from the design (spec 5.5, East US list prices of 2026-12-27; check the Azure pricing calculator before you approve):

| Item | Per month (estimate) |
|---|---|
| Azure Firewall Basic ($0.395/h) | about $288 |
| Application Gateway WAF_v2 (minimum capacity) | about $320 |
| PostgreSQL, Container Apps, private endpoints, logs | about $200 to $300 |
| **Running around the clock** | **about $800 to $900** |
| Firewall and Application Gateway stopped (see step 10) | about $200 to $300 (the rest keeps billing; public IPs and storage are small extras) |

The deployment also creates a monthly budget on the resource group (`budget-saa-pilot`, 1000 per month, `budgetAmount` in
`infra/modules/alerts.bicep`) with notifications at 80 percent actual, 100 percent actual and 100 percent forecast, sent to `alertEmail`.
The budget warns; it does not stop spending.

Create an **empty** resource group in `eastus` (Firewall Basic must be offered there; if it is not, use `eastus2` and set `location`
in the local parameters file (step 4)):

```
az login --tenant "$TENANT"
az account set --subscription "$SUB"
az group create --name "$RG" --location "$LOC"
export RG_ID="$(az group show --name "$RG" --query id --output tsv)"
```

Register the resource providers the template uses (a Contributor at resource-group scope cannot do this on its own):

```
for ns in Microsoft.App Microsoft.Authorization Microsoft.Consumption Microsoft.DBforPostgreSQL Microsoft.Insights \
          Microsoft.KeyVault Microsoft.ManagedIdentity Microsoft.Network Microsoft.OperationalInsights Microsoft.Storage; do
  az provider register --namespace "$ns"
done
```

## 1b. After the first `images-publish` run: make the seven GHCR packages public

GitHub Container Registry packages are **private by default**, even in a public repository, and the Container Apps environment pulls
them without a registry credential (the images hold only code that is already public; ruling RB1). After the first successful
`images-publish` run on `main`, open each package once (your profile or the organisation > Packages > `data-analyst-<target>` >
Package settings > Change visibility > Public) for all seven targets: `api`, `worker`, `mcp-ledger`, `mcp-vendor`, `mcp-docs`, `jobs`
and `web`. Then prove it **anonymously** (no `docker login`; log out first with `docker logout ghcr.io` if you were signed in):

```
export COMMIT=<the commit images-publish ran for>
for t in api worker mcp-ledger mcp-vendor mcp-docs jobs web; do
  docker manifest inspect "ghcr.io/godson90/data-analyst-$t:sha-$COMMIT" > /dev/null && echo "$t public" || echo "$t NOT readable"
done
```

All seven must print `public`. A package that is still private makes the plan job's digest lookup fail and, later, the app revision
fail to pull its image.

## 2. Two Entra app registrations for GitHub OIDC (plan and deploy)

The workflow uses two identities so the approval gate cannot be bypassed (see the header of `.github/workflows/deploy.yml`):

| Identity | GitHub environment | Federated subject | Roles on the resource group |
|---|---|---|---|
| `pilot-plan` app registration | `pilot-plan` (no reviewers, no credentials; only the masked parameters secret) | `repo:Godson90/data-analyst:environment:pilot-plan` | Reader, plus the custom role `Pilot what-if` |
| `pilot-deploy` app registration | `pilot` (required reviewers, the secrets) | `repo:Godson90/data-analyst:environment:pilot` | Contributor, plus Role Based Access Control Administrator with a condition (three fixed roles, service principals only) |

Each federated credential binds one environment. A role belongs to the identity, so never give the plan identity a write role.

### 2a. Create both app registrations and their federated credentials

```
for who in plan deploy; do
  az ad app create --display-name "state-audit-pilot-$who" --query appId --output tsv
done
```

Note the two app (client) ids as `<plan-client-id>` and `<deploy-client-id>`, then:

```
export PLAN_APP=<plan-client-id>
export DEPLOY_APP=<deploy-client-id>
az ad sp create --id "$PLAN_APP"
az ad sp create --id "$DEPLOY_APP"

az ad app federated-credential create --id "$PLAN_APP" --parameters '{
  "name": "github-pilot-plan",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:Godson90/data-analyst:environment:pilot-plan",
  "audiences": ["api://AzureADTokenExchange"]
}'
az ad app federated-credential create --id "$DEPLOY_APP" --parameters '{
  "name": "github-pilot",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:Godson90/data-analyst:environment:pilot",
  "audiences": ["api://AzureADTokenExchange"]
}'
export PLAN_SP="$(az ad sp show --id "$PLAN_APP" --query id --output tsv)"
export DEPLOY_SP="$(az ad sp show --id "$DEPLOY_APP" --query id --output tsv)"
```

### 2b. Plan identity: Reader plus the what-if role

The custom role is copied from the `deploy.yml` header (what-if runs with `--validation-level ProviderNoRbac`, which needs read
permission only). Save it as `whatif-role.json`, replacing the placeholders:

```
{"Name": "Pilot what-if", "IsCustom": true,
 "Description": "Run ARM what-if without write access.",
 "Actions": ["Microsoft.Resources/deployments/whatIf/action",
             "Microsoft.Resources/deployments/validate/action",
             "Microsoft.Resources/deployments/read",
             "Microsoft.Resources/deployments/operationStatuses/read"],
 "NotActions": [], "AssignableScopes": ["/subscriptions/<subscription-id>/resourceGroups/<resource-group-name>"]}
```

```
az role definition create --role-definition @whatif-role.json
az role assignment create --assignee-object-id "$PLAN_SP" --assignee-principal-type ServicePrincipal --role Reader --scope "$RG_ID"
az role assignment create --assignee-object-id "$PLAN_SP" --assignee-principal-type ServicePrincipal --role "Pilot what-if" --scope "$RG_ID"
```

### 2c. The custom reader role, then the deploy identity

The deployment never creates or edits a role definition (a deploy identity that could write role definitions could rewrite the
reader role and escalate). You create the one custom role it needs, once, from the committed file
`infra/roles/run-token-public-key-reader.json` (data action `Microsoft.KeyVault/vaults/keys/read` only: no sign, no private key).
Creating a role definition needs **Owner** or **User Access Administrator** on the resource group (the permission to create role definitions). Substitute your subscription and resource group, create the role, and read back its GUID:

```
sed -e "s|<subscription-id>|$SUB|g" -e "s|<resource-group>|$RG|g" infra/roles/run-token-public-key-reader.json > /tmp/reader-role.json
az role definition create --role-definition @/tmp/reader-role.json
rm -f /tmp/reader-role.json
export READER_ROLE_ID="$(az role definition list --custom-role-only true --name "Run-token public key reader ($RG)" --query "[0].name" --output tsv)"
echo "$READER_ROLE_ID"
```

Put that GUID in `runTokenReaderRoleId` in your filled parameters (step 4). Do not change the role afterwards without a
change record: the three tool servers hold it.

Now the deploy identity: **Contributor** on the resource group, plus **Role Based Access Control Administrator** with an ABAC
condition limited to the roles this deployment assigns. Nothing else (no right to write role definitions). Every role assignment in
the Bicep is in `infra/modules/secrets.bicep` (no other module assigns a role):

| Role | Id | Assigned to |
|---|---|---|
| Key Vault Crypto User | `12338af0-0e69-4776-bea7-57ae8d297424` | worker identity, on the `run-token` key |
| Key Vault Secrets User | `4633458b-17de-408a-b874-0445c86b69e6` | web identity (`auth-secret`, `entra-web-client-secret`), Application Gateway identity (`tls-cert`) |
| `Run-token public key reader (<resource-group-name>)` (custom, from the JSON above) | `$READER_ROLE_ID` | the three tool-server identities, on the `run-token` key |

```
az role assignment create --assignee-object-id "$DEPLOY_SP" --assignee-principal-type ServicePrincipal --role Contributor --scope "$RG_ID"
```

Condition (syntax checked against Microsoft's "delegate role assignment management with conditions" examples; condition version 2.0).
`GUIDS` holds the allowed role ids:

```
GUIDS="12338af0-0e69-4776-bea7-57ae8d297424, 4633458b-17de-408a-b874-0445c86b69e6, ${READER_ROLE_ID}"
CONDITION="((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {${GUIDS}} AND @Request[Microsoft.Authorization/roleAssignments:PrincipalType] ForAnyOfAnyValues:StringEqualsIgnoreCase {'ServicePrincipal'})) AND ((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR (@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {${GUIDS}} AND @Resource[Microsoft.Authorization/roleAssignments:PrincipalType] ForAnyOfAnyValues:StringEqualsIgnoreCase {'ServicePrincipal'}))"
az role assignment create --assignee-object-id "$DEPLOY_SP" --assignee-principal-type ServicePrincipal \
  --role "Role Based Access Control Administrator" --scope "$RG_ID" \
  --condition "$CONDITION" --condition-version 2.0
```

The condition limits both creating and deleting role assignments to those roles and to service-principal (managed identity)
principals. Managed identities appear as `ServicePrincipal`. If a deploy later fails with an authorization error on a role
assignment, read the error before widening the condition.

What this leaves the deploy identity able to do (a risk you accept, gated by `main`-only branches plus your approval): with
Contributor it can change any resource in the resource group, and it can assign exactly these three roles to managed identities in
the group (for example, give another identity signing rights on the run-token key). It cannot create or edit a role definition, assign
any other role, or assign to a user or group.

## 3. GitHub environments, variables and secrets

Create two environments (Settings > Environments) in `Godson90/data-analyst`:

1. **`pilot-plan`**: no required reviewers, no secrets. Deployment branches: `main` only.
2. **`pilot`**: required reviewers: you. Deployment branches: `main` only.

Variables (not secrets) on each environment. `AZURE_CLIENT_ID` differs: the plan app on `pilot-plan`, the deploy app on `pilot`.

```
gh variable set AZURE_CLIENT_ID       --env pilot-plan --repo "$REPO" --body "$PLAN_APP"
gh variable set AZURE_TENANT_ID       --env pilot-plan --repo "$REPO" --body "$TENANT"
gh variable set AZURE_SUBSCRIPTION_ID --env pilot-plan --repo "$REPO" --body "$SUB"
gh variable set AZURE_RESOURCE_GROUP  --env pilot-plan --repo "$REPO" --body "$RG"

gh variable set AZURE_CLIENT_ID       --env pilot --repo "$REPO" --body "$DEPLOY_APP"
gh variable set AZURE_TENANT_ID       --env pilot --repo "$REPO" --body "$TENANT"
gh variable set AZURE_SUBSCRIPTION_ID --env pilot --repo "$REPO" --body "$SUB"
gh variable set AZURE_RESOURCE_GROUP  --env pilot --repo "$REPO" --body "$RG"
```

`PILOT_PARAMETERS_B64` (the filled parameters, step 4) is a secret on **both** environments, not a variable: variables are not masked and step environment values are printed in public logs. It is set in step 4.

Secrets on **`pilot` only** (the plan job holds no credential; its one secret is the masked parameters blob from step 4):

```
openssl rand -base64 32 | gh secret set AUTH_SECRET --env pilot --repo "$REPO"
gh secret set ENTRA_WEB_CLIENT_SECRET --env pilot --repo "$REPO"      # paste the web app client secret value when prompted
base64 -i cert.pfx | tr -d '\n' | gh secret set TLS_CERT_PFX_BASE64 --env pilot --repo "$REPO"   # macOS
base64 -w0 cert.pfx | gh secret set TLS_CERT_PFX_BASE64 --env pilot --repo "$REPO"                # GNU/Linux
```

Certificate: Application Gateway reads the certificate from Key Vault as a secret, so the PFX must have **no password** and include the
full chain. If your PFX has a password, remove it (this writes the private key to a temporary file; delete it right after):

```
openssl pkcs12 -in cert.pfx -nodes -out cert-all.pem
openssl pkcs12 -export -in cert-all.pem -out cert.pfx -passout pass:
rm -f cert-all.pem
```

The certificate must match `publicHostName` (step 4).

## 4. Fill the pilot parameters (kept out of the repository)

`infra/main.parameters.pilot.json` stays in the repository as `REPLACE-...` placeholders. **Never commit the filled values**: the admin
group, user directory, mailbox, host name and Entra and Foundry ids are staff identity data and this repository is public.

1. Copy the committed file to a local file the repository ignores (`infra/*.local.json` is in `.gitignore`):

   ```
   cp infra/main.parameters.pilot.json infra/main.parameters.pilot.local.json
   ```

   Edit the copy and replace every `REPLACE-...` value (table below). **Delete the `images` parameter** from the copy (the
   workflow supplies the verified digests and the render step refuses a file that sets it). Leave `location`, `env` and `prefix`
   as they are (unless you changed region: then set `location`). You may delete every other parameter you did not change; the
   workflow lays the secret over the committed file, so a full filled copy and a partial one both work. The file may not set a
   secure value either (`authSecret`, `entraWebClientSecret`, `tlsCert`); the render step refuses them.
2. Store the **same** file, as base64 on one line (so GitHub masks it whole), in the secret `PILOT_PARAMETERS_B64` on **both** environments:

   ```
   base64 < infra/main.parameters.pilot.local.json | tr -d '\n' | gh secret set PILOT_PARAMETERS_B64 --env pilot-plan --repo "$REPO"
   base64 < infra/main.parameters.pilot.local.json | tr -d '\n' | gh secret set PILOT_PARAMETERS_B64 --env pilot      --repo "$REPO"
   ```

   Both must be identical: the deploy job refuses otherwise. Each job decodes its own copy, registers every value in it as a masked
   value, and renders the effective parameters. The plan job refuses while any `REPLACE-` remains in the rendered file and publishes
   its sha256; the deploy job renders again and stops if the hash differs, so what-if and create always use identical parameters.
   Change the secret on both environments together, before you re-run.
3. Keep the local copy outside git (it is ignored; do not rename it to a name the pattern misses) and do not paste it anywhere.
   Workflow logs never show your values: every value in the file is registered as masked at the start of each job, and the what-if
   step prints only change counts and resource types (the full result stays on the runner and is not uploaded).

| Parameter | What to put |
|---|---|
| `postgresAdminObjectId`, `postgresAdminName` | Object id and display name of the Entra group that administers Postgres (`postgresAdminType` is `Group`). The bootstrap identity is added automatically. |
| `alertEmail` | The operator mailbox for alerts and budget notices. It is the only way you learn of problems (step 11, monitor blind spot). |
| `budgetStartDate` | First day of a month, `yyyy-MM-dd` (for example the first of the current or next month). Fixed so a redeploy never changes it. |
| `signerExpiry` | `yyyy-MM-dd`, at most one year ahead. Key Vault notifies 30 days before; rotate before it (`docs/runbooks/run-token-rotation.md`). |
| `runTokenReaderRoleId` | `$READER_ROLE_ID` from step 2c (a GUID). |
| `entraTenantId` | `<tenant-id>`. |
| `entraApiAudience` | `api://<api client id>` (the API app registration). |
| `entraApiScope` | `api://<api client id>/Cases.ReadWrite`. |
| `entraWebClientId` | Client id of the `state-audit-web` app registration. |
| `publicHostName` | Your subdomain with no scheme, for example `audit.example.org`. It must match the certificate. |
| `dnsLabel` | Lowercase letters, digits, hyphens; unique in the region. The gateway's public address becomes `<dnsLabel>.eastus.cloudapp.azure.com`. |
| `userDirectoryJson` | A JSON string, user object id to name and roles, for example `"{\"<user-object-id>\": {\"display_name\": \"Pilot Auditor\", \"roles\": [\"auditor\"]}}"`. Roles are `auditor`, `supervisor`, `qa`, `data_steward`, `admin`, `oversight`. No secrets. |
| `foundryResourceEndpoint` | `https://<resource>.services.ai.azure.com/anthropic`. The firewall's allowed Foundry host is derived from it, so they cannot disagree. |
| `foundryDeployments` | Your deployment name for each of `triage`, `invoice_document`, `vendor`, `critic`, `workpaper`, `judge`. |

The workflow replaces the `images` block with the verified digests for the commit it deploys.

## 5. DNS

Create a CNAME at your DNS provider: `<publicHostName>` to `<dnsLabel>.eastus.cloudapp.azure.com`. The deployment output `appGwFqdn`
shows the target after deploy. The workflow's last step waits up to 10 minutes for `https://<publicHostName>/healthz`, so create the
record **before** you approve the deploy or the run fails at the very end (the infrastructure is already deployed by then; re-run).

## 6. Entra: sign-in redirect

In the `state-audit-web` app registration add the redirect URI
`https://<publicHostName>/api/auth/callback/microsoft-entra-id` (Authentication > Web). The Conditional Access policy "Require MFA"
from `docs/entra-app-registration.md` already targets both apps, so nothing else changes there. Make sure each pilot user has an app
role on `state-audit-api` and an entry in `userDirectoryJson`.

## 7. Foundry access for the worker (after the first deploy, before the first dossier)

No Foundry key is stored. The worker's managed identity signs in with Entra and needs `Cognitive Services User` on your Foundry
resource (which may be in another resource group). Run this **after** the first deploy created the identity `id-saa-pilot-worker`:

```
export WORKER_PRINCIPAL="$(az identity show --resource-group "$RG" --name id-saa-pilot-worker --query principalId --output tsv)"
az role assignment create --assignee-object-id "$WORKER_PRINCIPAL" --assignee-principal-type ServicePrincipal \
  --role "Cognitive Services User" \
  --scope "/subscriptions/<foundry-subscription-id>/resourceGroups/<foundry-resource-group>/providers/Microsoft.CognitiveServices/accounts/<foundry-resource-name>"
```

(The same id is in the deployment output `identities.worker.principalId`.) Role assignment can take a few minutes to take effect.

## 8. Run the deploy workflow

1. Actions > `deploy-pilot` > Run workflow, `ref` = `main` (or a commit whose images CI published).
2. The **plan** job (environment `pilot-plan`, no credentials) verifies every image digest and its attestation, then runs what-if.
   Open the run summary. It shows the count per change type (`Create`, `Modify`, `Delete` and so on) and the resource types changed;
   it deliberately omits resource names and property values, because this repository is public. On a first deploy everything is
   `Create`. Read it. Nothing unexpected should be `Delete`.
3. Nothing role-related to prepare here: the reader role and the constrained assignment exist from step 2. If the deploy fails with an
   authorization error on a role assignment, read it against the condition in step 2c.
4. The **deploy** job (environment `pilot`) now waits for you. Approve it (Review deployments). It creates the resources
   (expect 30 to 60 minutes the first time), runs the `caj-saa-pilot-bootstrap` job (migrations, the checkpoint tables and database
   roles), then the `caj-saa-pilot-pilot-load` job (synthetic data, step 9), and only then waits for each app (`ca-saa-pilot-web`,
   `-api`, `-worker`, `-mcp-ledger`, `-mcp-vendor`, `-mcp-docs`) to be `Running`, then for `/healthz`. The API refuses to start without a
   data extract and the worker refuses to start without the checkpoint tables, which is why both jobs run first. Each app has its own
   10 minute deadline, and the wait stops at once when a revision reports `Failed`, `Degraded` or `ActivationFailed`.
5. If the first create fails while Application Gateway fetches `tls-cert` from Key Vault (role propagation), **re-run the workflow**.
6. After deploy, check that Application Gateway's backend health is **Healthy**:
   `az network application-gateway show-backend-health --resource-group "$RG" --name agw-saa-pilot`.
   Not Healthy usually means the web app is not Running, or the certificate does not match `publicHostName`.
7. Do step 7 (Foundry role) now if you have not.

## 9. Load synthetic data and run the smoke checklist

The deploy workflow has already run the `pilot-load` job (step 8). It generates synthetic data, attests it, runs detection, loads it
and seeds cases round-robin to the auditors in `userDirectoryJson`. The job's arguments include `--if-empty` (set in
`infra/modules/apps.bicep`), so starting it again is harmless: it exits 0 with "already loaded" when data exists. Check the result:

```
az containerapp job execution list --resource-group "$RG" --name caj-saa-pilot-pilot-load --output table
```

The latest execution shows `Succeeded`. (To start it by hand, for example after you changed the user directory before any case was
worked, use `az containerapp job start --resource-group "$RG" --name caj-saa-pilot-pilot-load`; it still never reloads over existing
data, and a full reload needs a fresh database.) Then sign in at `https://<publicHostName>` as each pilot role (with MFA) and check:

- [ ] The case list loads (an auditor sees only assigned cases; supervisor, qa and oversight see the roles' views).
- [ ] A dossier generates for a case. This also proves the worker reaches the tool servers over the internal environment's TLS and
      reaches Foundry through the firewall. If it fails with a 401 or 403 from Foundry, check step 7; with a timeout, check the firewall
      allow-list matches `foundryResourceEndpoint`.
- [ ] Export PDF downloads.
- [ ] The audit log screen shows "chain verified".
- [ ] A tool call appears in the audit log for that dossier run.
- [ ] Optional egress test: open a shell in the worker with `az containerapp exec --resource-group "$RG" --name ca-saa-pilot-worker --command sh`
      and request `https://example.com`; it must fail. The images have no `curl`, so use Python inside the shell:
      `python -c "import urllib.request; urllib.request.urlopen('https://example.com', timeout=10)"` (an error or timeout is the pass). Seeing the firewall's denied-call log is a monitor query, which is
      private-only (step 11); you can rely on the failed request alone.
- [ ] No page offers an original invoice file (expected: document viewing is dev-only in the pilot).

Wording rule when you test: the system flags anomalies and potential exceptions that require verification. If any screen says
"fraud", "inflated", "kickback" or "bid rigging", that is a defect; report it.

## 10. Daily stop and start

Application Gateway and Azure Firewall are the two big fixed costs. The scripts stop and start them (PowerShell 7 with `Az.Network`
is required: the Azure CLI cannot deallocate the firewall). Both scripts take `--dry-run` (prints the commands, no Azure call) and
`--base` if you changed `prefix` or `env`:

```
scripts/azure/pilot-stop.sh "$RG" --dry-run
scripts/azure/pilot-stop.sh "$RG"        # end of day
scripts/azure/pilot-start.sh "$RG"       # start of day: firewall first, then gateway
```

While stopped there is no public entry and no egress: users cannot sign in, and the worker cannot reach Foundry. After a start,
`pilot-start.sh` compares the firewall's private IP with the spoke route table's next hop and warns if they differ; if it does,
update the `0.0.0.0/0` route in `rt-saa-pilot-spoke` to the firewall's current private IP (egress stays broken until you do).
Re-check `/healthz` and backend health after each start.

Cost of leaving it running (estimates, see step 1): about $800 to $900 a month. Stopped, about $200 to $300. Both pieces together are about $600 a
month when always on; stopping them 14 hours a day and all weekend would remove roughly 70 percent of that (estimate).

## 11. Certificate renewal, key rotation, monitor access

**Certificate renewal** (before the certificate expires; put the expiry date in your calendar, no alert covers it): obtain the new PFX
(no password, full chain), replace the GitHub secret, and re-run the workflow:

```
base64 -i new-cert.pfx | tr -d '\n' | gh secret set TLS_CERT_PFX_BASE64 --env pilot --repo "$REPO"   # macOS
base64 -w0 new-cert.pfx | gh secret set TLS_CERT_PFX_BASE64 --env pilot --repo "$REPO"                # GNU/Linux
```

The deployment writes a new `tls-cert` secret version. Application Gateway picks up the new version within 4 hours (it polls Key
Vault for the secret). Check the served certificate afterwards: `openssl s_client -connect <publicHostName>:443 -servername <publicHostName> </dev/null | openssl x509 -noout -dates`.

**Run-token key**: rotation is in `docs/runbooks/run-token-rotation.md`. Key Vault has public access disabled, so key operations
need a change record there (a time-boxed, verified vault opening is described in that runbook).

**Monitor query access (change record).** The Log Analytics workspace disables public ingestion and, by default, public query
(`monitorQueryAccess` = `Disabled`), and the private link scope allows private access only. Operators therefore cannot read logs
from a laptop. This is a deliberate blind spot: what you see is the alert email from the action group (audit verification failed or
stale, budget). Diagnostic settings and alert rules run on the Azure backbone and are unaffected. The pilot has no jump box or
Bastion, so there is no machine inside the network to query from either. To read logs (for example a firewall denial), open a change
record, set `monitorQueryAccess` to `Enabled` (add `"monitorQueryAccess": { "value": "Enabled" }` to the parameters file on a
reviewed branch merged to `main`), run the workflow, query, then set it back to `Disabled` and run the workflow again. Keep it open
for at most 24 hours. Verify it is closed again: `az monitor log-analytics workspace show --resource-group "$RG" --workspace-name log-saa-pilot --query publicNetworkAccessForQuery --output tsv`
must print `Disabled`. Record who, when, why and that check. Azure Monitor's private DNS zones in `hub.bicep` are commercial-cloud names; Azure Government needs the `.us` variants.

## 12. Tear-down

Delete the resource group (this destroys everything, including the audit data):

```
az group delete --name "$RG"
```

Key Vault has purge protection and 90-day soft delete, so the vault name stays reserved for 90 days after deletion and the vault
cannot be purged earlier. The vault name is derived from the resource group id, so recreating a group with the same name in the same
subscription collides with the soft-deleted vault; use a different group name for a redeploy. Remove the two app registrations, the custom roles
(`Pilot what-if`, `Run-token public key reader`) and the GitHub environments if you will not redeploy. The storage immutability
policy is never locked by this deployment; if someone locked it, the account cannot be deleted until the retention period ends.
