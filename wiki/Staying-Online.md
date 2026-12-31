# Staying Online

An alarm is only useful while it has power and can reach you. I strongly advise backup
power for Home Assistant and a second internet connection.

## Backup power

Put a UPS or battery backup on everything between a sensor and your phone:

- the Home Assistant machine
- Zigbee, Z-Wave and other hubs
- network switches and Wi-Fi access points
- the router and the modem
- cameras and sirens that plug into the wall

One missed switch in that chain is enough to stop the alerts. A clean shutdown matters
too: losing power suddenly can damage storage, so have Home Assistant shut down before the
battery runs out.

## Backup internet

A second connection keeps phone alerts and remote access working when the main line is
down. Starlink is a good fit because it doesn't share the cable or phone line into the
house.

- Use a router that switches over by itself.
- Put the Starlink equipment on backup power as well.
- If you connect from outside by opening a port on your router, that may not work over
  Starlink. Home Assistant Cloud, or a VPN your home connects out to, avoids the problem.

## What still works

| | No internet | No power, no backup |
|---|---|---|
| Local sensors, sirens and lights | Yes | No |
| Phone alerts away from home | No | No |
| Cloud speakers and voices | Maybe not | No |
| Being told that it's down | No | No |

Home Assistant can't tell you it has stopped. Use an outside service that watches it and
alerts you when it stops answering.

## Test it

1. Unplug the main internet line and run `kiai.test_output` for `phones`. Check a phone on
   mobile data.
2. Plug it back in, switch the wall power off, and do it again.
3. Repeat every few months. Batteries wear out.
