#!/usr/bin/env bash
# Run in Oracle Cloud Shell (not on the VM). Opens SSH to kapp-main through the free OCI Bastion, so the VM's
# firewall can refuse SSH from the internet. First run creates the bastion (once, about 5 minutes).
#   kapp-ssh.sh            interactive shell on kapp-main
#   kapp-ssh.sh -t cmd     run cmd with a terminal (for prompts)
#   kapp-ssh.sh 'cmd'      run one command
#   kapp-ssh.sh --scp SRC DEST   copy with scp through the bastion; write the VM side as kapp:PATH
# Needs: ~/.ssh/kapp-main (the key the VM was created with) and the OCI CLI (built into Cloud Shell).
set -euo pipefail
KEY=~/.ssh/kapp-main
T=${OCI_TENANCY:?run this in Oracle Cloud Shell}
REGION=${OCI_REGION:-us-ashburn-1}
NAME=kappbastion

inst=$(oci compute instance list -c "$T" --display-name kapp-main --lifecycle-state RUNNING --query 'data[0].id' --raw-output)
[ -n "$inst" ] && [ "$inst" != null ] || { echo "kapp-main is not running"; exit 1; }
priv=$(oci compute instance list-vnics --instance-id "$inst" --query 'data[0]."private-ip"' --raw-output)
sub=$(oci compute instance list-vnics --instance-id "$inst" --query 'data[0]."subnet-id"' --raw-output)

bid=$(oci bastion bastion list -c "$T" --name "$NAME" --bastion-lifecycle-state ACTIVE --all --query 'data[0].id' --raw-output 2>/dev/null || true)
if [ -z "$bid" ] || [ "$bid" = null ]; then
  echo "creating bastion $NAME in the VM's subnet (one time)..."
  # client list 0.0.0.0/0: Cloud Shell's address changes; every session still needs Joan's OCI login and this key
  bid=$(oci bastion bastion create -c "$T" --bastion-type standard --name "$NAME" --target-subnet-id "$sub" \
        --client-cidr-list '["0.0.0.0/0"]' --max-session-ttl 10800 \
        --wait-for-state SUCCEEDED --max-wait-seconds 900 --query 'data.resources[0].identifier' --raw-output)
fi

sid=$(oci bastion session list --bastion-id "$bid" --session-lifecycle-state ACTIVE --all \
      --query "data[?\"target-resource-details\".\"target-resource-private-ip-address\"=='$priv'] | [0].id" --raw-output 2>/dev/null || true)
if [ -z "$sid" ] || [ "$sid" = null ]; then
  sid=$(oci bastion session create-port-forwarding --bastion-id "$bid" --ssh-public-key-file "$KEY.pub" \
        --target-private-ip "$priv" --target-port 22 --session-ttl 10800 --display-name kapp-main \
        --wait-for-state SUCCEEDED --max-wait-seconds 300 --query 'data.resources[0].identifier' --raw-output)
fi
state=$(oci bastion session get --session-id "$sid" --query 'data."lifecycle-state"' --raw-output)
for _ in $(seq 1 30); do [ "$state" = ACTIVE ] && break; sleep 5
  state=$(oci bastion session get --session-id "$sid" --query 'data."lifecycle-state"' --raw-output); done
host="host.bastion.$REGION.oci.oraclecloud.com"
# a new bastion connection per command (ProxyCommand); a long lived -L tunnel was dropped by the bastion after one use
PX="ssh -i $KEY -o StrictHostKeyChecking=accept-new -W %h:%p -p 22 $sid@$host"
OPTS=(-i "$KEY" -o HostKeyAlias=kapp-main -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -o "ProxyCommand=$PX")
if [ "${1:-}" = --scp ]; then shift; exec scp -q -r "${OPTS[@]}" "${@//kapp:/ubuntu@$priv:}"; fi
if [ "${1:-}" = -t ]; then shift; OPTS+=(-t); fi
exec ssh "${OPTS[@]}" "ubuntu@$priv" "$@"
