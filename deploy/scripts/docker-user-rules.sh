#!/bin/sh
# The DOCKER-USER rules of the stack. Two close the way out of the proxy's and the broker's networks (docs/ops/install.md,
# "No way out for the proxy and the broker"). Those networks are not masqueraded, which stops only the return path: their
# packets would still leave the server with their private source address. These rules drop every NEW connection from
# them to anywhere outside their own subnet; answers to connections coming in are not NEW, so the published ports keep
# working.
#
# A third rule limits how many connections one address outside may hold open to the proxy at once
# (PROXY_CONNECTIONS_PER_ADDRESS, default 500), so that no single one can take all that the proxy has: nginx counts a
# connection for its own limits only once its request has been read, the firewall from its first packet. A connection
# over the number is not answered, and gets in as soon as another ends. A whole farm behind one public address fits:
# docs/ops/install.md has the count. Cloudflare's tunnel is on the proxy's own network and is not counted.
#
#   sh docker-user-rules.sh [FARM_ENV]           put in each rule that is not there (iptables -C before -I: never a
#                                                duplicate, so it runs at every Docker start)
#   sh docker-user-rules.sh --check [FARM_ENV]   exit 1, naming it, when a rule is missing (the reboot test, the
#                                                go-live checklist)
#
# The subnets are farm.env's EDGE_SUBNET and MQTT_EDGE_SUBNET, the number its PROXY_CONNECTIONS_PER_ADDRESS; a changed
# number takes the place of the one before (FARM_ENV, default /opt/balik/deploy/farm.env); one it does not say is the
# default of deploy/compose.yml. A file that is not there is refused, and no rule is put in: the networks it would name
# are not known. As root, on the host. The go-live stack workflow runs it (step network).
set -eu
check=0
if [ "${1:-}" = --check ]; then check=1; shift; fi
env=${1:-/opt/balik/deploy/farm.env}
if [ ! -r "$env" ]; then
  echo "FAIL  $env cannot be read: the farm's networks are not known, so no rule is looked at or put in (docs/ops/install.md, step 3)"
  exit 1
fi
setting() { sed -n "s/^$1=//p" "$env" | tail -n 1; }
front=$(setting EDGE_SUBNET || true)
edge=$(setting MQTT_EDGE_SUBNET || true)
front=${front:-172.31.250.0/24}
edge=${edge:-172.31.252.0/24}
missing=0
for net in "$front" "$edge"; do
  if iptables -C DOCKER-USER -s "$net" ! -d "$net" -m conntrack --ctstate NEW -j DROP 2> /dev/null; then
    echo "ok    DOCKER-USER drops new connections from $net to outside it"
  elif [ "$check" = 1 ]; then
    echo "FAIL  DOCKER-USER has no rule for $net: the way out of its network is open"
    missing=1
  else
    iptables -I DOCKER-USER -s "$net" ! -d "$net" -m conntrack --ctstate NEW -j DROP
    echo "added DOCKER-USER drops new connections from $net to outside it"
  fi
done

limit=$(setting PROXY_CONNECTIONS_PER_ADDRESS || true)
limit=${limit:-500}
case "$limit" in *[!0-9]*) limit=0 ;; esac
if [ "$limit" -lt 20 ]; then
  echo "FAIL  PROXY_CONNECTIONS_PER_ADDRESS in $env is not a whole number of 20 or more: no limit is put in"
  exit 1
fi
set -- ! -s "$front" -d "$front" -p tcp --syn -m connlimit --connlimit-above "$limit" --connlimit-mask 32 \
  --connlimit-saddr -j DROP
if iptables -C DOCKER-USER "$@" 2> /dev/null; then
  echo "ok    DOCKER-USER lets one address hold $limit connections to the proxy ($front)"
elif [ "$check" = 1 ]; then
  echo "FAIL  DOCKER-USER has no limit of $limit connections for one address to the proxy ($front)"
  missing=1
else
  old=$(iptables -S DOCKER-USER | grep -F -- " -d $front " | grep -F -- ' --connlimit-above ' || true)
  iptables -I DOCKER-USER "$@"
  echo "added DOCKER-USER lets one address hold $limit connections to the proxy ($front)"
  # the number before this one, as iptables itself writes the rule
  echo "$old" | while read -r _ chain rule; do
    # shellcheck disable=SC2086
    [ -z "$chain" ] || iptables -D "$chain" $rule
  done
fi
exit "$missing"
