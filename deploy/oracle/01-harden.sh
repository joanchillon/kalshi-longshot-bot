#!/usr/bin/env bash
# Step 1 (run once as root on a fresh Ubuntu 24.04 VM, x86_64 or aarch64): updates, SSH lockdown, host firewall,
# automatic security updates, fail2ban, swap, journald limits. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"; source config/settings.env
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
case "$(uname -m)" in x86_64|aarch64) ;; *) echo "warning: unexpected architecture $(uname -m)";; esac
python3 -c "import ipaddress,sys; ipaddress.ip_network(sys.argv[1])" "${SSH_ALLOW_CIDR:-}" 2>/dev/null \
  || { echo "set SSH_ALLOW_CIDR in config/settings.env first"; exit 1; }
# refuse to run unless this SSH session comes from inside SSH_ALLOW_CIDR (else the firewall locks us out)
client=${SSH_CLIENT%% *}
[ -n "$client" ] || client=$(who -m 2>/dev/null | sed -n 's/.*(\(.*\)).*/\1/p')
if ! python3 -c "import ipaddress,sys; sys.exit(0 if ipaddress.ip_address(sys.argv[1]) in ipaddress.ip_network(sys.argv[2]) else 1)" \
     "${client:-none}" "$SSH_ALLOW_CIDR" 2>/dev/null; then
  echo "you are connected from ${client:-unknown}, outside SSH_ALLOW_CIDR=$SSH_ALLOW_CIDR: connect through the Bastion first"; exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get -yq upgrade
apt-get -yq install python3 python3-venv python3-pip git tzdata fail2ban unattended-upgrades \
    iptables-persistent jq curl ca-certificates

# --- SSH: keys only, no root, only the admin account
install -m 644 /dev/null /etc/ssh/sshd_config.d/10-kapp.conf
cat > /etc/ssh/sshd_config.d/10-kapp.conf <<EOF
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
AllowUsers ${ADMIN_USER}
X11Forwarding no
AllowAgentForwarding no
MaxAuthTries 3
EOF
sshd -t && systemctl reload ssh

# --- Host firewall. The subnet's OCI security list is shared with the Alpaca VM and is left alone, so this is the
# layer that closes SSH to the internet. IPv4: loopback, established, ICMP, and SSH from SSH_ALLOW_CIDR only
# (the Bastion). IPv6: no inbound SSH. Outbound stays open (the bots only call out).
iptables -P INPUT ACCEPT
iptables -F INPUT
iptables -A INPUT -i lo -j ACCEPT
iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -A INPUT -p icmp -j ACCEPT
iptables -A INPUT -p tcp -s "$SSH_ALLOW_CIDR" --dport 22 -m conntrack --ctstate NEW -j ACCEPT
iptables -A INPUT -j REJECT --reject-with icmp-host-prohibited
ip6tables -P INPUT ACCEPT
ip6tables -F INPUT
ip6tables -A INPUT -i lo -j ACCEPT
ip6tables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
ip6tables -A INPUT -p ipv6-icmp -j ACCEPT
ip6tables -A INPUT -j REJECT
netfilter-persistent save

# --- fail2ban for sshd
cat > /etc/fail2ban/jail.d/sshd.local <<'EOF'
[sshd]
enabled = true
maxretry = 5
bantime = 1h
EOF
systemctl enable --now fail2ban

# --- automatic security updates: install daily, but NEVER reboot on their own.
# Reboots happen only from kapp-reboot.timer (Sunday 12:30 UTC = 4:30 am Pacific), and only if an
# update asked for one (/var/run/reboot-required). See systemd/kapp-reboot.*.
cat > /etc/apt/apt.conf.d/52kapp-upgrades <<'EOT'
Unattended-Upgrade::Automatic-Reboot "false";
EOT
systemctl enable --now unattended-upgrades

# --- swap, so a memory spike slows things down instead of killing a bot
if ! swapon --show | grep -q /swapfile; then
  fallocate -l "${SWAP_GB}G" /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
sysctl -w vm.swappiness=10 >/dev/null; echo 'vm.swappiness=10' > /etc/sysctl.d/90-kapp.conf

# --- keep logs bounded
mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=1G\nMaxRetentionSec=30day\n' > /etc/systemd/journald.conf.d/kapp.conf
systemctl restart systemd-journald

timedatectl set-timezone UTC
echo "harden: done"
