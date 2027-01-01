#!/usr/bin/env bash
# Render the effective pilot parameters file: the committed placeholders in
# infra/main.parameters.pilot.json with the staff-identity values laid over them. The workflow
# decodes the masked environment secret PILOT_PARAMETERS_B64 and passes the JSON to this script
# in the shell variable PILOT_PARAMETERS_JSON. Those values (admin group, user directory,
# addresses) must never be committed to this public repository.
#
# PILOT_PARAMETERS_JSON is an ARM parameters document, {"parameters": {"<name>": {"value": ...}}}.
# It may be partial or a full filled copy of the committed file; each parameter it names replaces
# the committed one. It may not set `images` or a secure parameter (the workflow supplies those).
#
# Usage: PILOT_PARAMETERS_JSON=... scripts/azure/render-pilot-params.sh OUTPUT_FILE
# Writes OUTPUT_FILE (mode 600) and prints its sha256. Never prints a parameter value.
set -euo pipefail
out="${1:?usage: render-pilot-params.sh OUTPUT_FILE}"
base="$(dirname "$0")/../../infra/main.parameters.pilot.json"
: "${PILOT_PARAMETERS_JSON:?the environment variable PILOT_PARAMETERS_JSON is not set (see docs/runbooks/pilot-deploy.md step 4)}"

jq -e '(.parameters | type) == "object" and all(.parameters[]; type == "object" and has("value"))' \
  <<<"$PILOT_PARAMETERS_JSON" >/dev/null \
  || { echo "PILOT_PARAMETERS_JSON must be {\"parameters\": {\"<name>\": {\"value\": ...}}}" >&2; exit 1; }

banned="$(jq -r '.parameters | keys[] | select(. == "images" or . == "authSecret" or . == "entraWebClientSecret" or . == "tlsCert")' <<<"$PILOT_PARAMETERS_JSON")"
if [ -n "$banned" ]; then
  echo "PILOT_PARAMETERS_JSON may not set: $(echo "$banned" | tr '\n' ' ')" >&2
  exit 1
fi

unknown="$(jq -rn --slurpfile b "$base" --argjson o "$PILOT_PARAMETERS_JSON" '$o.parameters | keys[] | select(. as $k | $b[0].parameters | has($k) | not)')"
if [ -n "$unknown" ]; then
  echo "PILOT_PARAMETERS_JSON names parameters the template does not take: $(echo "$unknown" | tr '\n' ' ')" >&2
  exit 1
fi

(umask 077; jq --argjson o "$PILOT_PARAMETERS_JSON" '.parameters += $o.parameters' "$base" > "$out")
if command -v sha256sum >/dev/null; then sha256sum "$out" | cut -d' ' -f1; else shasum -a 256 "$out" | cut -d' ' -f1; fi
