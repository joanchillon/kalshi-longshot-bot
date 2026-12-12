#!/usr/bin/env bash
# Run in Oracle Cloud Shell (not on the VM). Copy of deploy/oracle/cloudshell/kapp-ssh.sh with kalrec as the target:
# SSH to the kalrec recorder VM through the same OCI Bastion as kapp-main (same subnet).
#   kalrec-ssh.sh            interactive shell on kalrec
#   kalrec-ssh.sh -t cmd     run cmd with a terminal (for prompts)
#   kalrec-ssh.sh 'cmd'      run one command
#   kalrec-ssh.sh --scp SRC DEST   copy with scp through the bastion; write the VM side as kalrec:PATH
# Needs: ~/.ssh/kalrec (the key the VM was created with) and the OCI CLI (built into Cloud Shell).
# It never creates the Bastion: run ~/kapp-ssh.sh once first if the Bastion is gone.
set -euo pipefail
KEY=~/.ssh/kalrec
T=${OCI_TENANCY:?run this in Oracle Cloud Shell}
REGION=${OCI_REGION:-us-ashburn-1}
NAME=kappbastion

inst=$(oci compute instance list -c "$T" --display-name kalrec --lifecycle-state RUNNING --query 'data[0].id' --raw-output)
[ -n "$inst" ] && [ "$inst" != null ] || { echo "kalrec is not running"; exit 1; }
priv=$(oci compute instance list-vnics --instance-id "$inst" --query 'data[0]."private-ip"' --raw-output)

bid=$(oci bastion bastion list -c "$T" --name "$NAME" --bastion-lifecycle-state ACTIVE --all --query 'data[0].id' --raw-output 2>/dev/null || true)
[ -n "$bid" ] && [ "$bid" != null ] || { echo "Bastion $NAME not found: run ~/kapp-ssh.sh once (it creates it)"; exit 1; }

sid=$(oci bastion session list --bastion-id "$bid" --session-lifecycle-state ACTIVE --all \
      --query "data[?\"target-resource-details\".\"target-resource-private-ip-address\"=='$priv'] | [0].id" --raw-output 2>/dev/null || true)
if [ -z "$sid" ] || [ "$sid" = null ]; then
  sid=$(oci bastion session create-port-forwarding --bastion-id "$bid" --ssh-public-key-file "$KEY.pub" \
        --target-private-ip "$priv" --target-port 22 --session-ttl 10800 --display-name kalrec \
        --wait-for-state SUCCEEDED --max-wait-seconds 300 --query 'data.resources[0].identifier' --raw-output)
fi
state=$(oci bastion session get --session-id "$sid" --query 'data."lifecycle-state"' --raw-output)
for _ in $(seq 1 30); do [ "$state" = ACTIVE ] && break; sleep 5
  state=$(oci bastion session get --session-id "$sid" --query 'data."lifecycle-state"' --raw-output); done
host="host.bastion.$REGION.oci.oraclecloud.com"
# a new bastion connection per command (ProxyCommand), as in kapp-ssh.sh
PX="ssh -i $KEY -o StrictHostKeyChecking=accept-new -W %h:%p -p 22 $sid@$host"
OPTS=(-i "$KEY" -o HostKeyAlias=kalrec -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -o "ProxyCommand=$PX")
if [ "${1:-}" = --scp ]; then shift; exec scp -q -r "${OPTS[@]}" "${@//kalrec:/ubuntu@$priv:}"; fi
if [ "${1:-}" = -t ]; then shift; OPTS+=(-t); fi
exec ssh "${OPTS[@]}" "ubuntu@$priv" "$@"
