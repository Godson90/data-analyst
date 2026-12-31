# Runbook: rotate the run-token signing key

Run tokens (`agents/run_token.py`) are ES256 JWS tokens. The worker signs them; the MCP servers
(ledger, vendor, docs) verify them with public keys looked up by the token header's `kid`. A
token lives at most `MCP_RUN_TOKEN_TTL_SECONDS` (default 900 s, hard maximum 3600 s) and is
refused as soon as its run finishes. Because servers accept every key in
`MCP_RUN_TOKEN_PUBLIC_KEYS` (dev and CI) or every enabled version of the Key Vault key (pilot and
prod: `MCP_RUN_TOKEN_KEY_VAULT_KEY`, read with the tool server's own identity), a rotation has no
downtime: add the new key first, switch the signer, and retire the old key once every token it
signed has expired.

Controls: IA-5 (authenticator management), IA-9, SC-12 (key management), SC-23, AC-12.

## When

- On the rotation schedule set by IT Audit & Information Security.
- At once if a signing key may be exposed (dev or CI key leaked, Key Vault access misused, a
  server found holding a private key). For a suspected compromise, do step 4 immediately after
  step 3 instead of waiting for the TTL: in-flight runs fail their next tool call and can be
  re-run.

## Change log

Record each step below in the change log (ticket or change record): date and time (UTC), who,
old `kid`, new `kid`, environment, and the result of each check. Never paste a private key,
a token or an `Authorization` header into the change log, a ticket or a chat.

## Steps

### 1. Create the new key

Pilot and prod (Azure Key Vault, private key never leaves the vault). The key is `run-token` in the vault created by
`infra/modules/secrets.bicep`; its rotation policy emails a notice 30 days before expiry (`runTokenKeyExpiry`). You rotate by creating
a **new version** of that key:

```
az keyvault key rotate --vault-name <vault> --name run-token
az keyvault key show --vault-name <vault> --name run-token --query key.kid -o tsv
```

The versioned key id printed by the last command (`https://<vault>.vault.azure.net/keys/run-token/<version>`) is the new `kid`.
No public key is downloaded or copied (`az keyvault key download` is not used): the tool servers read the public keys themselves.

These are Key Vault data-plane calls, and the vault has public access disabled with no jump box in the network, so they do not work
from a laptop. Under a change record, open the vault for your own address only for the duration of the rotation, with your own
temporary `Key Vault Crypto Officer` role on the key, then close it again:

```
az keyvault update --name <vault> --public-network-access Enabled --default-action Deny
az keyvault network-rule add --name <vault> --ip-address <your-public-ip>
az role assignment create --assignee <you> --role "Key Vault Crypto Officer" --scope <vault-id>/keys/run-token
# rotate and show, as above, then close:
az role assignment delete --assignee <you> --role "Key Vault Crypto Officer" --scope <vault-id>/keys/run-token
az keyvault network-rule remove --name <vault> --ip-address <your-public-ip>
az keyvault update --name <vault> --public-network-access Disabled
```

The next deploy sets the vault back to Disabled in any case. Record the open and close times in the change log.

The worker's managed identity needs the `Key Vault Crypto User` role (sign) on the key. Each tool
server's identity has a custom role with only `Microsoft.KeyVault/vaults/keys/read` on this key
(public material; no private-key operation), and `MCP_RUN_TOKEN_KEY_VAULT_KEY` is the unversioned
key URL (`https://<vault>.vault.azure.net/keys/<name>`).

Dev and CI (local key):

```
.venv/bin/python -m scripts.run_token_keys --out out/dev-new
```

It writes `run_token_signing.pem` (mode 0600; never printed or committed) and
`run_token_public_keys.json`, and prints the new `kid` (the key's RFC 7638 thumbprint).

Record: new `kid`, key created.

### 2. Add the new public key to every MCP server

Pilot and prod: nothing to change. The ledger, vendor and docs servers load every enabled
version at start and every 10 minutes, and reload once, at most every 30 seconds, when they see
an unknown `kid`, so the new version is trusted within 10 minutes at the latest. Wait for that
(or restart the servers to load it at once) before step 3.

Dev and CI: set `MCP_RUN_TOKEN_PUBLIC_KEYS` to a JSON object holding both keys:

```
{"<old kid>": "<old public PEM>", "<new kid>": "<new public PEM>"}
```

Restart the ledger, vendor and docs servers. Check each starts (a malformed entry stops it at
startup) and that dossier runs still succeed with tokens signed by the old key.

Record: servers updated, both kids listed, runs still succeed.

### 3. Switch the worker to the new key

Pilot and prod: the worker signs with the key version named by `MCP_RUN_TOKEN_KEY_VAULT_KEY_ID` (a versioned id, the deployment
output `runTokenKeyIdWithVersion`). It does not follow the latest version by itself: a redeploy of the pilot workflow updates it
(check the new value after the run, and that the `ca-saa-pilot-worker` revision is the new one). Dev and CI:
set `MCP_RUN_TOKEN_SIGNING_KEY` to the new private key. Restart the worker. Start a dossier run
and check its tool calls succeed (`agent_steps` tool rows with outcome 200); a token whose `kid`
the servers do not hold is refused with `unauthorized: unknown key`.

Record: time of the switch (T), first successful run id.

### 4. Retire the old key after the maximum TTL

Wait until T + `MCP_RUN_TOKEN_TTL_SECONDS` (at most 3600 s).

Pilot and prod: disable the old Key Vault key version, which needs the same temporary vault access as step 1 (open it again under
the change record)
(`az keyvault key set-attributes --vault-name <vault> --name run-token --version <old version> --enabled false`).
The servers drop a disabled version at their next refresh (within 10 minutes; restart them to
drop it at once). Tokens signed by it are refused from then on (`unauthorized: unknown key`).

Dev and CI: set `MCP_RUN_TOKEN_PUBLIC_KEYS` to the new key only, restart the servers, and delete
the old `run_token_signing.pem`.

Record: time of removal, old version disabled or old key file deleted, runs still succeed.

## Rollback

Before step 4 the old key is still trusted: set the worker back to the old key and restart.
After step 4, repeat steps 2 and 3 with the key you want to return to.
