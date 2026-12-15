#!/bin/sh
# САМО ЧЕТЕНЕ на входовете DI1..DI6 + PWRFAIL.  probe.sh <секунди> [debounce, напр. 2ms]
SECS=${1:-10}
DEB=${2:-}
pkill -x gpiomon 2>/dev/null
sleep 0.3
echo "старт $(date +%H:%M:%S), $SECS s, филтър: ${DEB:-без}"
echo "състояние DI1..DI6: $(gpioget -c gpiochip0 --numeric 13 19 16 26 20 21)"
if [ -n "$DEB" ]; then P="-p $DEB"; else P=""; fi
timeout "$SECS" gpiomon -c gpiochip0 -e falling $P -F '%o' 13 19 16 26 20 21 18 > /tmp/probe.log 2>&1
echo "падащи фронтове (1 на импулс) по входове:"
for pair in DI1:13 DI2:19 DI3:16 DI4:26 DI5:20 DI6:21 PWRFAIL:18; do
  n=${pair%%:*}; o=${pair##*:}
  c=$(grep -cx "$o" /tmp/probe.log)
  [ "$c" -gt 0 ] && echo "  $n (BCM$o): $c"
done
echo "общо: $(wc -l < /tmp/probe.log)"
