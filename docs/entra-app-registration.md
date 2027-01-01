# Entra ID app registrations for workbench sign-in

You do these steps in the Entra admin center (https://entra.microsoft.com). Nothing here has been done for you. The workbench (`web/`) signs users in with Auth.js (authorization code + PKCE). The API validates the access token it receives (v2.0 issuer, audience, and an `amr` claim that contains `mfa`).

Throughout, `<tenant>` is the Directory (tenant) ID.

## 1. API app registration

1. Identity > Applications > App registrations > New registration. Name `state-audit-api`, single tenant, no redirect URI.
2. Note the Application (client) ID: `<api client id>`.
3. Expose an API:
   - Application ID URI: accept `api://<api client id>`. This value is the API's `ENTRA_API_AUDIENCE`.
   - Add a scope: name `Cases.ReadWrite`, who can consent: Admins only, with a display name and description such as "Read and update audit cases". State: Enabled.
4. App roles > Create app role, six times. Allowed member types: Users/Groups. Enable each. The Value must be exactly:

   | Display name | Value |
   |---|---|
   | Auditor | `auditor` |
   | Supervisor | `supervisor` |
   | QA | `qa` |
   | Data steward | `data_steward` |
   | Admin | `admin` |
   | Oversight | `oversight` |

5. Manifest: set `"accessTokenAcceptedVersion": 2` (under `api` in the new manifest format, top level in the older AAD Graph format). Save. Without this, Entra issues v1.0 access tokens (issuer `https://sts.windows.net/<tenant>/`), and the API rejects them because it expects the v2.0 issuer `https://login.microsoftonline.com/<tenant>/v2.0`.
6. Token configuration > Add optional claim > token type **Access** > tick `amr` > Add. Accept the prompt to add the Microsoft Graph permission if one appears. `amr` is NOT in these access tokens by default, and the API refuses any token whose `amr` lacks `mfa` (it answers 401 with `WWW-Authenticate: Bearer error="insufficient_claims"`).
7. Enterprise applications > `state-audit-api` > Users and groups: assign each pilot user (or a group) to one of the roles. Users with no role get no access.

## 2. Web app registration

1. New registration. Name `state-audit-web`, single tenant. Platform: **Web**. Redirect URIs:
   - `http://localhost:3000/api/auth/callback/microsoft-entra-id`
   - `https://<publicHostName>/api/auth/callback/microsoft-entra-id` (the pilot's public host name, the `publicHostName` value in your filled pilot parameters, kept in the `PILOT_PARAMETERS_B64` secret (its source is the local file `infra/main.parameters.pilot.local.json`); add it before the first pilot sign-in, see `docs/runbooks/pilot-deploy.md` step 6).
2. Note the client ID: this is `AUTH_MICROSOFT_ENTRA_ID_ID`.
3. Certificates & secrets > New client secret. Copy the **value** straight into your secret store (it is shown once): `AUTH_MICROSOFT_ENTRA_ID_SECRET`. Never paste it into chat, a ticket or a file in the repo.
4. API permissions > Add a permission > My APIs > `state-audit-api` > Delegated > `Cases.ReadWrite`. Then "Grant admin consent". Keep the default `User.Read`. `openid`, `profile`, `email` and `offline_access` are requested at sign-in.
5. Authentication: leave implicit grant and hybrid flows unticked.

## 3. Conditional Access: require MFA

Requires Entra ID P1 (your trial is enough).

1. Protection > Conditional Access > New policy. Name `Require MFA`.
2. Users: the pilot users or group (exclude a break-glass account).
3. Target resources > Cloud apps > Select apps: both `state-audit-api` and `state-audit-web`.
4. Grant > Grant access > Require multifactor authentication.
5. Enable policy: On (use Report-only first if you want to see the effect).

The policy makes Entra perform MFA; the `amr` optional claim (step 1.6) is what lets the API see that it happened.

## 4. Environment values

Web (set in the host's secret store for non-dev; locally in your own untracked web environment file):

- `AUTH_SECRET`: a random value, e.g. `openssl rand -base64 33`.
- `AUTH_MICROSOFT_ENTRA_ID_ID`, `AUTH_MICROSOFT_ENTRA_ID_SECRET`: from section 2.
- `AUTH_MICROSOFT_ENTRA_ID_ISSUER`: `https://login.microsoftonline.com/<tenant>/v2.0`
- `ENTRA_API_SCOPE`: `api://<api client id>/Cases.ReadWrite`
- `AUTH_URL`: the web app's public URL (`http://localhost:3000` locally), and `AUTH_TRUST_HOST=true` behind a proxy.
- `API_BASE_URL` as today. `APP_ENV` must not be `dev`.

API: `ENTRA_TENANT_ID=<tenant>` and `ENTRA_API_AUDIENCE=api://<api client id>` (plus the existing `prod_app` settings).

`DEV_TOKENS` and `DEV_BEARER_TOKEN` are ignored by the web app unless `APP_ENV=dev`.

## 5. Verify the token settings

Sign in once, obtain an access token for the API, and decode it **in a local tool**. Never paste a real token into a third-party site (jwt.ms, jwt.io and similar): a token is a credential.

Local decode (payload only, nothing is sent anywhere; the token is read from your clipboard so it does not land in shell history):

```
pbpaste | python3 -c 'import sys,json,base64; t=sys.stdin.read().strip().split(".")[1]; print(json.dumps(json.loads(base64.urlsafe_b64decode(t+"="*(-len(t)%4))), indent=2))'
```

(`pbpaste` is macOS; on Linux use `xclip -o` or `wl-paste`.) Check:

- `ver` is `"2.0"` and `iss` is `https://login.microsoftonline.com/<tenant>/v2.0`. If `ver` is `"1.0"`, `accessTokenAcceptedVersion` is not 2 (step 1.5).
- `aud` matches the value you set as `ENTRA_API_AUDIENCE`.
- `scp` contains `Cases.ReadWrite` and `roles` contains your role value.
- `amr` is present and contains `"mfa"`. If `amr` is missing, the optional claim is not added (step 1.6). If `amr` is present without `mfa`, the Conditional Access policy did not apply to this sign-in (check its targets and users, then sign in again with a fresh session).

## 6. If the API answers 401 `insufficient_claims`

The workbench treats that as an invalid session and sends the user to the sign-in page (no automatic retry loop). If it keeps happening, the token lacks `mfa` in `amr`: re-check section 3 and section 5.
