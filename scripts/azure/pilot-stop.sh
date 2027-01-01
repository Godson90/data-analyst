#!/usr/bin/env bash
# Stop the billable network pieces of the pilot to save cost (Application Gateway, Azure Firewall).
# THE USER RUNS THIS SCRIPT. Claude never runs it: it changes a live Azure subscription.
# Prerequisites: signed-in `az` (az login) and PowerShell 7 (`pwsh`) with the Az.Network module,
# because Microsoft documents firewall deallocation only through Azure PowerShell
# (https://learn.microsoft.com/azure/firewall/firewall-faq#how-can-i-stop-and-start-azure-firewall);
# the az CLI can only remove IP configurations, not deallocate.
#
# Usage: scripts/azure/pilot-stop.sh RESOURCE_GROUP [--base saa-pilot] [--dry-run]
# --dry-run prints the commands and makes no Azure call.
set -euo pipefail

BASE="saa-pilot"
DRY=0
RG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --base) shift; BASE="${1:?--base needs a value}" ;;
    -h|--help) sed -n 2,10p "$0"; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) [ -z "$RG" ] && RG="$1" || { echo "unexpected argument: $1" >&2; exit 2; } ;;
  esac
  shift
done
[ -n "$RG" ] || { echo "usage: $0 RESOURCE_GROUP [--base saa-pilot] [--dry-run]" >&2; exit 2; }

AGW="agw-${BASE}"
AFW="afw-${BASE}"
PS_STOP="\$fw = Get-AzFirewall -Name '${AFW}' -ResourceGroupName '${RG}'; \$fw.Deallocate(); Set-AzFirewall -AzureFirewall \$fw | Out-Null"

run() {
  if [ "$DRY" = 1 ]; then printf 'DRY-RUN: %s\n' "$*"; else "$@"; fi
}

# Stop the public entry first, then the egress firewall. Billing stops for both while stopped.
run az network application-gateway stop --resource-group "$RG" --name "$AGW"
run pwsh -NoProfile -Command "$PS_STOP"
echo "stop complete for ${AGW} and ${AFW} in ${RG}$([ "$DRY" = 1 ] && echo ' (dry run, nothing changed)')"
