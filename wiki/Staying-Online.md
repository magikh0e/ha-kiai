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

### EcoFlow

I like EcoFlow power stations for this. They run far longer than a small UPS, and I
contribute to the [EcoFlow integration for Home Assistant](https://github.com/tolwi/hassio-ecoflow-cloud), which shows the battery
level next to your alarm. Check that your model has a UPS mode, and that everything plugged
into it stays on when you switch the wall power off.

This warns you while there is still time to act. Use your own battery sensor and phone:

```yaml
alias: Backup battery is running down
triggers:
  - trigger: numeric_state
    entity_id: sensor.your_ecoflow_battery_level
    below: 30
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: Backup power
      message: The alarm's backup battery is below 30%.
```

The integration reads from EcoFlow's cloud, so the level stops updating if the internet is
down too. That is one more reason for a backup connection.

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

## Afterwards

About a minute after it is back, Kiaʻi tells your phones how long it was off, whether the
alarm is armed, and which doors and windows are open now that were closed before:

> **Back after an outage:** Kiaʻi was off from 2:10 AM to 2:45 AM (35 min). It looks like a
> power cut or a crash. The alarm is armed (night). Open now, closed before: Lanai Door.

- You get it after any power cut or crash, and when Home Assistant was shut down for five
  minutes or more. An ordinary restart or update stays quiet.
- Times are right to about a minute.
- It can't know what happened in between. A door that was opened and closed again leaves no
  trace.
- If the internet is still down, it waits. While it does, it checks once a minute whether the
  service that delivers alerts to your phone can be reached. The report is also under
  **Notifications** and in the activity log.
- You get it in test mode too, because the outage was real.

## Test it

1. Unplug the main internet line and run `kiai.test_output` for `phones`. Check a phone on
   mobile data.
2. Plug it back in, switch the wall power off, and do it again.
3. Repeat every few months. Batteries wear out.
