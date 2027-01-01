<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/kiai/brand/dark_icon@2x.png">
    <img src="custom_components/kiai/brand/icon@2x.png" width="200" alt="Kiaʻi logo: a shield holding a house with a watchful eye">
  </picture>
</p>

# Kiaʻi

*Hawaiian: guard, watchman.*

A self-hosted security system for Home Assistant. It turns the door, motion, leak and
camera entities you already have into an alarm, set up entirely in the UI.

> **Kiaʻi alerts you, not a monitoring center.** It stops working if Home Assistant
> loses power, and phone alerts need internet. It does not replace smoke or CO alarms.
>
> **Plan for outages.** Put Home Assistant, your hubs and your network gear on a backup
> power source, such as a UPS or battery. Have a backup internet connection, such as
> Starlink or cellular, on backup power too. See [Staying online](docs/setup.md#staying-online).

![The Kiaʻi dashboard with the house in night mode, the lab disarmed, and the other zones fully armed](docs/images/dashboard.png)

The Monitor screen switches to the camera nearest whatever just tripped:

![The Monitor screen showing the lab camera after lab motion set off the alarm](docs/images/monitor.png)

<details>
<summary>More screenshots</summary>

**An alarm, in the dark theme**

![The dashboard while garage motion sets off the alarm in the Outbuildings zone](docs/images/alarm.png)

**The entry delay, on a phone**

<img src="docs/images/phone-entry-delay.png" width="300" alt="The phone view asking you to disarm after the front door opened">

</details>

## What it does

- **Alarm panel** with home, night, away and vacation modes, exit and entry delays, and
  a PIN per person. State survives a restart, including mid-alarm.
- **Zones** give other buildings their own panel. The house can be in night mode while the
  lab and garage are fully armed, and you can disarm only the lab to work late.
- **Sensor roles** decide what each sensor means:

  | Role | Watched in | When it trips |
  |---|---|---|
  | Entry doors | Every armed mode | Starts the entry delay (instant in home mode by default) |
  | Windows and openings | Every armed mode | Alarm at once |
  | Interior sensors | Away, vacation | Alert first; alarm when a second device confirms |
  | Hazards | Always | Critical alert and voice, no siren |
  | Vehicles | Every armed mode | Phone alert only |

- **Escalating response:** phones at once, then voice and flashing lights, then sirens.
  Lights and speaker volume go back to how they were. One failed device never stops the
  others.
- **Buttons on phone alerts:** silence the noise, sound the alarm, or arm anyway without
  opening the app. Disarming still takes your PIN, if you set one.
- **Live view:** one camera entity that switches to the camera in the same area as the
  sensor that just tripped, armed or not. Put it on a wall tablet.
- **Camera evidence:** three snapshots per camera, same-area camera first. The alert goes
  out immediately and the picture follows. Pictures of you coming home are deleted when
  you disarm in time. Look back at the rest on the dashboard or under **Media**.
- **Privacy:** flip camera privacy switches, or turn cameras off, while people are home.
- **Health checks** warn about offline or low-battery devices, and arming is refused when
  something is open or offline unless you choose to skip it.
- **Outage reports:** after a power cut or crash, your phone hears how long Kiaʻi was off
  and which doors are open now that were closed before.
- **Presence:** remind you, or arm, when everyone leaves. It never disarms by itself.

## Install

[![Open Kiaʻi in the Marketplace on your Home Assistant](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=magikh0e&repository=ha-kiai&category=integration)

1. Select the button above, then **Add** and **Install**. Adding a repository by link needs a
   free GitHub account, and the Marketplace shows you how to connect it.
2. Kiaʻi's setup opens by itself. Check the suggested sensor roles: inside
   doors belong under interior sensors.
3. Open the integration's options to add phones, speakers, lights, sirens, cameras and
   PINs.

The Marketplace is built into Home Assistant 2026.11 and later. To find Kiaʻi without the
button, go to **Settings → Marketplace → Add from link** and enter `magikh0e/ha-kiai`.
Updates show up in Home Assistant too, and need a restart.

**On 2026.10, or by hand:** add this repository to HACS as a custom integration repository, or
copy `custom_components/kiai` into `/config/custom_components/`. Restart Home Assistant, then go
to **Settings → Devices & services → Add integration → Kiaʻi**.

The [setup guide](docs/setup.md) walks through each screen and has the
[dashboard](docs/dashboard.yaml) shown above.

The [wiki](https://github.com/magikh0e/ha-kiai/wiki) goes further: zones, sensor roles,
automations and troubleshooting. Ask questions in [Discussions](https://github.com/magikh0e/ha-kiai/discussions).

## Status

Kiaʻi is new. It has automated tests and a demo home, but few hours in real houses, so keep
test mode on until you trust it and don't make it your only protection yet.

- Needs Home Assistant **2026.10** or later.
- Sirens have only been tried with simulated devices. Test yours before you rely on it.
- Zones are the newest part and have mostly run in the demo home.

Found a security hole? Please report it privately: see the [security policy](SECURITY.md).

## Going live

Kiaʻi starts in **test mode**: alerts go to your phones marked **TEST**, as normal
notifications, and to Home Assistant's own notification list. No speakers, lights,
sirens or cameras are used.

1. Run each output once with the `kiai.test_output` action. It works in test mode.
2. Arm, open doors, and walk around for a few days. Watch **Last event**.
3. Turn off **Test mode**. You need at least one phone, light, speaker or siren first, and
   everything has to be disarmed.

Once you have PINs, turning test mode back on takes one that works in every zone. The switch
can't ask for it, so do it in Kiaʻi's settings under **Test mode**.

## Entities and actions

- `alarm_control_panel.kiai`: attributes `mode`, `triggered_by`, `not_protected`, and `until`
  while a delay is running.
- `alarm_control_panel.kiai_<zone>`: one for each zone, with the same attributes.
- `binary_sensor.kiai_ready_to_arm`, `_problem`, `_hazard`
- `button.kiai_arm_anyway`: there for two minutes after arming was refused, and arms without
  the sensors that were in the way. Attributes `request`, `skipping` and `summary`.
- `sensor.kiai_countdown`: when the exit or entry delay runs out
- `sensor.kiai_last_event`: the last 20 events in `history`
- `switch.kiai_test_mode`
- `camera.kiai_live_view`, if you picked any cameras: attributes `source` (the camera on
  screen), `sensor` and `since`.
- `kiai.arm` with `mode`, `panel`, `code` and `force`; `kiai.test_output` (administrators);
  `kiai.set_test_mode` with `enabled` and `code`
- Every event also fires `kiai_event` for your own automations.

`alarm_control_panel.alarm_trigger` is a panic button and never asks for a PIN.

## Good to know

- An open door that was skipped is protected again as soon as it closes once.
- Arming the house checks every zone that follows it. If one has something open, nothing is
  armed and you are told what it is.
- With one interior sensor, turn off movement confirmation. Otherwise movement alone will
  only ever alert you.
- PINs protect the alarm panel, not Home Assistant. Anyone who can sign in can switch a
  siren or camera off directly, and an administrator can change anything. Give guests and
  wall tablets their own account without administrator rights.
- Use a PIN of six digits or more. Kiaʻi stores PINs hashed, but Home Assistant's own
  database and backups record each PIN as it is typed. See
  [PINs in the database](docs/setup.md#pins-in-the-database).
- Pressing panic while armed, or while leaving, does not disarm. The alarm arms itself again
  when it times out.
- If you unplug a camera on purpose, add it to **Cameras you sometimes unplug** as well.
  It is not reported as offline, and is used again whenever it is plugged in. There are no
  pictures from it while it is unplugged.
- The live view needs each camera and sensor to have the right **area** in Home Assistant.
  If a sensor trips where there is no camera, the view stays where it was. It refreshes
  about once a second, and says "No picture" when a camera is off or not answering.
- Snapshots are stored in `/config/kiai_evidence`, not in the public `www` folder.
  They are included in backups and expire after 14 days by default. Links sent to phones
  work for 24 hours, or until Home Assistant restarts. Removing Kiaʻi leaves the pictures
  behind, so delete that folder yourself. Anyone who can log in to Home Assistant can look
  at them.

## Development

Tests need Linux and Python 3.14:

```bash
pip install -r requirements_test.txt
pytest
```

[dev/](dev/README.md) has a ready-made Home Assistant with demo devices.

`engine.py` holds the alarm rules and imports nothing from Home Assistant.

## License

MIT
