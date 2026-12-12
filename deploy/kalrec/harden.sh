#!/usr/bin/env bash
# kalrec step 1 (run once as root on the fresh Ubuntu 24.04 aarch64 VM, through the Bastion). Same host firewall
# as deploy/oracle/01-harden.sh: SSH only from SSH_ALLOW_CIDR (the Bastion), nothing else open. Plus SSH lockdown,
# unattended-upgrades for SECURITY patches only, fail2ban, a small swap and journald limits. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"; source ./settings.env
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
[ "$(uname -m)" = aarch64 ] || echo "warning: expected aarch64 (A1), got $(uname -m)"
python3 -c "import ipaddress,sys; ipaddress.ip_network(sys.argv[1])" "${SSH_ALLOW_CIDR:-}" 2>/dev/null \
  || { echo "set SSH_ALLOW_CIDR in settings.env first"; exit 1; }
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
apt-get -yq install python3 python3-venv python3-pip tzdata fail2ban unattended-upgrades \
    iptables-persistent ca-certificates

# --- SSH: keys only, no root, only the admin account
install -m 644 /dev/null /etc/ssh/sshd_config.d/10-kalrec.conf
cat > /etc/ssh/sshd_config.d/10-kalrec.conf <<EOC
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
AllowUsers ${ADMIN_USER}
X11Forwarding no
AllowAgentForwarding no
AllowTcpForwarding no
MaxAuthTries 3
EOC
sshd -t && systemctl reload ssh

# --- Host firewall, identical rules to 01-harden.sh. The subnet's security list is shared with kapp-main and the
# Alpaca VM and is left alone. IPv4: loopback, established, ICMP, SSH from SSH_ALLOW_CIDR only. IPv6: no SSH.
# Outbound stays open (the recorders and the uploader only call out).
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
cat > /etc/fail2ban/jail.d/sshd.local <<'EOC'
[sshd]
enabled = true
maxretry = 5
bantime = 1h
EOC
systemctl enable --now fail2ban

# --- unattended-upgrades: security origins only (the #clear lines drop Ubuntu's default list first).
# Reboot only when an update asks for it, at 12:30 UTC (4:30 am Pacific); the recorders restart on boot and the gap
# shows in the data. The engine does not depend on this VM.
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOC'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOC
cat > /etc/apt/apt.conf.d/52kalrec-upgrades <<'EOC'
#clear Unattended-Upgrade::Allowed-Origins;
#clear Unattended-Upgrade::Origins-Pattern;
Unattended-Upgrade::Allowed-Origins {
        "${distro_id}:${distro_codename}-security";
        "${distro_id}ESMApps:${distro_codename}-apps-security";
        "${distro_id}ESM:${distro_codename}-infra-security";
};
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "12:30";
EOC
systemctl enable --now unattended-upgrades
unattended-upgrade --dry-run 2>&1 | grep -i "allowed origins" || true

# --- small swap
if ! swapon --show | grep -q /swapfile; then
  fallocate -l "${SWAP_GB}G" /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# --- keep logs bounded
mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=500M\nMaxRetentionSec=30day\n' > /etc/systemd/journald.conf.d/kalrec.conf
systemctl restart systemd-journald

timedatectl set-timezone UTC
echo "harden: done"
