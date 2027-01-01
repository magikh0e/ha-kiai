# Setting up Kiaʻi

After you install it, go to **Settings → Devices & services → Add integration → Kiaʻi**.
First you choose your sensors. Everything else has a default and can be changed later
with the gear icon on the Kiaʻi page. Each screen saves by itself and takes you back to the
menu.

<img src="images/options.png" width="420" alt="The Kiaʻi options menu">

## Sensors

Kiaʻi fills these in from what Home Assistant knows about your devices. Check each list
before you submit. Inside doors, such as a bedroom door, belong under **Interior
sensors**. Otherwise they can set off the alarm at night.

<img src="images/sensors.png" width="420" alt="Choosing what each sensor means">

## Delays and arming

- **Entry delay** is how long you have to disarm after opening an entry door. Home mode
  defaults to 0, so a door sounds the alarm at once.
- **Confirm movement with a second sensor** cuts false alarms. Turn it off if you only
  have one interior sensor.
- **If something is open when arming** decides whether Kiaʻi refuses, or arms and skips
  that sensor until it has been closed once.

<img src="images/timing.png" width="420" alt="Delays and arming rules">

## Cameras and the live view

Pick your cameras under **Cameras and privacy**. Then give each camera the same area as
the sensors it can see, under **Settings → Areas**. That is how Kiaʻi knows which camera
to show and which snapshot to send first.

You get one extra camera, **Live view**, that always shows the camera nearest the last
sensor that tripped. It works while disarmed and in test mode too. If you turn cameras
off while people are home, it says "No picture" until they are back on.

![The Monitor screen following the driveway gate](images/monitor-driveway.png)

## Alerts, voice, lights and sirens

Phones are alerted at once. Voice and lights follow after 5 seconds and sirens after 15,
unless you change that. Phones appear here once they have the Home Assistant app and
notifications turned on. When you open an entry door, they get **Disarm now**, which goes
away once you disarm. Speakers also need a text-to-speech engine.

Fill in **Dashboard to open from an alert**, such as `/kiai-security`, to go straight to the
alarm panel when you tap an alert.

<img src="images/responses.png" width="420" alt="Choosing phones, speakers, lights and sirens">

## Zones

A zone is a part of the property with its own alarm panel, such as a lab or a garage. You
don't need any for a single house.

1. Give your sensors the right **area**, under **Settings → Areas**.
2. Choose **Zones**, then **Add a zone**, name it, and pick its areas. It takes over every sensor there.
   Everything else belongs to the house.
3. Choose what it does when the house changes. By default it is fully armed whenever the
   house is armed, and stays armed when you disarm the house.

<img src="images/zone.png" width="420" alt="Settings for the lab zone">

See [Zones](https://github.com/magikh0e/ha-kiai/wiki/Zones) for how they work together.

## PINs

Under **PINs**, add one for each person. Once there is a PIN, disarming always needs one. If
you have zones, a PIN can be limited to some of them. The first one has to work everywhere.

Use six digits or more. Five wrong PINs within an hour lock that user out for a minute, and
each further lockout lasts twice as long, up to an hour. Other users can still disarm.

### PINs in the database

Kiaʻi only keeps a hash of each PIN. But Home Assistant records every action in its history,
including the PIN that was typed, and backups contain that history. To stop recording
actions, add this to `configuration.yaml` and restart:

```yaml
recorder:
  exclude:
    event_types:
      - call_service
```

The logbook then can't always say who changed something. PINs recorded earlier disappear when
Home Assistant deletes old history, after 10 days unless you changed that.

## Dashboard

[dashboard.yaml](dashboard.yaml) is the dashboard in the screenshots, including the
**Monitor** screen. It uses only built-in cards.

1. Go to **Settings → Dashboards → Add dashboard** and start from scratch.
2. Open it, choose **Edit**, then **Raw configuration editor** from the menu.
3. Paste the file and change the zone, door, gate, motion, hazard and camera entities to yours.

Phone alerts have buttons of their own. See
[Buttons on alerts](https://github.com/magikh0e/ha-kiai/wiki/Alerts-and-Sirens#buttons-on-alerts).

If something is open or offline when you arm, **Arm anyway** appears for two minutes and
says what it will skip. A PIN you entered for the refused request still counts. The zones'
**Arm** buttons can't ask for a PIN, so they don't work if you turned on **Ask for a PIN to
arm**. **Disarm** can ask for one.

## Staying online

An alarm is only useful while it has power and can reach you. Backup power for Home
Assistant and a second internet connection are strongly advised.

- **Backup power:** put a UPS or battery backup on everything between a sensor and your
  phone: the Home Assistant machine, Zigbee, Z-Wave or other hubs, network switches,
  Wi-Fi access points, the router and the modem. Cameras and sirens that plug into the
  wall need it too. A power station with a UPS mode, such as an EcoFlow, runs longer than a
  small UPS, and the [EcoFlow integration](https://github.com/tolwi/hassio-ecoflow-cloud) shows its battery level in Home Assistant.
- **Backup internet:** a second connection, such as Starlink or cellular, keeps phone
  alerts and remote access working when the main line is down. Use a router that switches over by
  itself, and put the Starlink equipment on backup power as well.
- **Without internet**, sensors, sirens and lights that work locally carry on, but phone
  alerts away from home do not arrive. Cloud speakers and voices may stop too.
- **Without power**, Home Assistant cannot tell you it is down. An outside service that
  watches it and alerts you when it stops answering covers that gap.

Test it: unplug the main internet line, check that a `kiai.test_output` alert reaches a
phone on mobile data, then do the same with the wall power off.

## Going live

Kiaʻi starts in test mode. See [Going live](../README.md#going-live) before you turn it
off.
