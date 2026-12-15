#!/bin/sh
# Временно: дава IP на HMI панела по eth0 (DHCP) и записва към кого се опитва да се свърже.
# Не пипа Wi-Fi, не се стартира като услуга; спира сам след SECS секунди.
SECS=${1:-90}
sudo ip addr add 192.168.100.1/24 dev eth0 2>/dev/null
sudo timeout "$SECS" tcpdump -i eth0 -n -e -l 'not port 22 and not ip6' > /tmp/hmi_tcpdump.log 2>&1 &
sudo timeout "$SECS" dnsmasq --no-daemon --conf-file=/dev/null --interface=eth0 --bind-interfaces --except-interface=lo \
  --port=0 --dhcp-range=192.168.100.50,192.168.100.60,255.255.255.0,10m \
  --dhcp-option=3,192.168.100.1 --dhcp-option=6,192.168.100.1 --dhcp-leasefile=/tmp/hmi.leases --log-dhcp \
  > /tmp/hmi_dnsmasq.log 2>&1
sleep 1
echo "=== DHCP:"; grep -E 'DHCPACK|DHCPOFFER|vendor class|client provides name|requested options' /tmp/hmi_dnsmasq.log | head -12
echo "=== към кого се свързва HMI (без DHCP/ARP шум):"
grep -vE 'BOOTP|DHCP' /tmp/hmi_tcpdump.log | grep -E 'ARP|Flags|UDP|> ' | head -40
echo "=== цели (IP.порт), по брой:"
grep -oE '192\.168\.100\.5[0-9]\.[0-9]+ > [0-9.]+' /tmp/hmi_tcpdump.log | awk '{print $3}' | sed 's/\.\([0-9]*\)$/ порт \1/' | sort | uniq -c | sort -rn | head
grep -oE 'Request who-has [0-9.]+ tell [0-9.]+' /tmp/hmi_tcpdump.log | sort | uniq -c | sort -rn | head
