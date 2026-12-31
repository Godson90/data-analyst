#!/usr/bin/env bash
# Start the pilot's network pieces again after pilot-stop.sh (Azure Firewall, then Application Gateway).
# THE USER RUNS THIS SCRIPT. Claude never runs it: it changes a live Azure subscription.
# Prerequisites: signed-in `az` (az login) and PowerShell 7 (`pwsh`) with the Az.Network module.
# Allocation follows Microsoft's documented sequence for a firewall with a management NIC (always
# the case for the Basic SKU): Allocate($vnet, $dataPip, $mgmtPip), then Set-AzFirewall
# (https://learn.microsoft.com/azure/firewall/firewall-faq#how-can-i-stop-and-start-azure-firewall).
# The firewall's private IP can change on start. The script compares it with the spoke route
# table's next hop and warns; if it differs, update the route (or redeploy infra) before relying on it.
#
# Usage: scripts/azure/pilot-start.sh RESOURCE_GROUP [--base saa-pilot] [--dry-run]
# --dry-run prints the commands and makes no Azure call.
set -euo pipefail

BASE="saa-pilot"
DRY=0
RG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --base) shift; BASE="${1:?--base needs a value}" ;;
    -h|--help) sed -n 2,13p "$0"; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) [ -z "$RG" ] && RG="$1" || { echo "unexpected argument: $1" >&2; exit 2; } ;;
  esac
  shift
done
[ -n "$RG" ] || { echo "usage: $0 RESOURCE_GROUP [--base saa-pilot] [--dry-run]" >&2; exit 2; }

AGW="agw-${BASE}"
AFW="afw-${BASE}"
HUB="vnet-${BASE}-hub"
PIP="pip-${AFW}"
PIP_MGMT="pip-${AFW}-mgmt"
ROUTE_TABLE="rt-${BASE}-spoke"
PS_START="\$fw = Get-AzFirewall -Name '${AFW}' -ResourceGroupName '${RG}'; \$vnet = Get-AzVirtualNetwork -ResourceGroupName '${RG}' -Name '${HUB}'; \$pip = Get-AzPublicIpAddress -ResourceGroupName '${RG}' -Name '${PIP}'; \$mgmt = Get-AzPublicIpAddress -ResourceGroupName '${RG}' -Name '${PIP_MGMT}'; \$fw.Allocate(\$vnet, \$pip, \$mgmt); Set-AzFirewall -AzureFirewall \$fw | Out-Null"

run() {
  if [ "$DRY" = 1 ]; then printf 'DRY-RUN: %s\n' "$*"; else "$@"; fi
}

run pwsh -NoProfile -Command "$PS_START"
run az network application-gateway start --resource-group "$RG" --name "$AGW"

if [ "$DRY" = 1 ]; then
  printf 'DRY-RUN: compare az network firewall show -g %s -n %s (private IP) with the %s default route next hop\n' "$RG" "$AFW" "$ROUTE_TABLE"
  echo "start complete for ${AFW} and ${AGW} in ${RG} (dry run, nothing changed)"
  exit 0
fi

fw_ip="$(az network firewall show --resource-group "$RG" --name "$AFW" --query 'ipConfigurations[0].privateIPAddress' --output tsv)"
hop="$(az network route-table route list --resource-group "$RG" --route-table-name "$ROUTE_TABLE" --query "[?addressPrefix=='0.0.0.0/0'].nextHopIpAddress | [0]" --output tsv)"
if [ "$fw_ip" != "$hop" ]; then
  echo "WARNING: firewall private IP is ${fw_ip} but ${ROUTE_TABLE} sends 0.0.0.0/0 to ${hop}. Egress stays broken until the route is updated." >&2
fi
echo "start complete for ${AFW} and ${AGW} in ${RG}"
