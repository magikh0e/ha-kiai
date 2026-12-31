# Zones

A zone is a part of the property with its own alarm panel: a lab, a garage, a guest house.
The rest is **the house**, on the main Kiaʻi panel. If you only have a house, skip this page.

![The house in night mode with the lab disarmed and the other zones fully armed](../docs/images/dashboard.png)

## How zones follow the house

You normally only touch the house's panel. Each zone follows it, and you choose how. These
are the defaults:

| House | Zone |
|---|---|
| Home or night | Armed away, so motion sensors count as well |
| Away | Armed away |
| Vacation | Armed vacation |
| Disarmed | Stays as it is |

So at night you can walk around the house while the lab and garage are fully armed. Coming
home and disarming the house doesn't unlock the other buildings, unless you set a zone to
**Disarm** along with it.

A zone can also be armed and disarmed by itself on its own panel. To work late in the lab,
disarm only the lab. It stays disarmed until you arm it or change the house to another mode.

## Set one up

1. Put the building's sensors and cameras in the right **area**, under **Settings → Areas**.
2. In Kiaʻi's options, choose **Zones**, then **Add a zone**. Pick its areas and how it follows the house.
3. Make the door you walk in through an **entry door**, so you have time to disarm.
4. Arm the house in test mode, walk into the building, and check which alert you get.

If you move a sensor to another area later, it changes zone by itself. If you remove a zone,
its sensors go back to the house.

**Confirm movement with a second sensor** is off for a new zone, because a small building
often has only one motion sensor. Turn it on if there are two or more.

## Good to know

- **Arming the house is all or nothing.** If a zone that follows it has something open,
  nothing is armed and the message says where. The **anyway** buttons skip it as usual.
- **Every zone has its own delays running.** Disarming one never silences an alarm in another.
- **Alerts say where**, such as "Alarm in Lab: Lab motion". Two alarms are two notifications.
- **Phones, sirens, lights and speakers are shared** by all zones.
- **Leak, smoke and gas sensors** are always on, in every zone.
- **Privacy switches and cameras** follow the zone their area is in.
- **When everyone leaves**, a zone you had disarmed is armed again too, if you use that
  setting and the zone is set to arm in away mode.

## PINs for one zone

When you add a PIN you can limit it to some zones, for someone who only needs the shed. The
first PIN has to work everywhere, so someone can always disarm the whole property.

A limited PIN can't get around this through the house. If it disarms the house, or changes
its mode, zones it doesn't work in stay as they are. The same goes for arming the house
without a PIN: zones that are already armed don't change.
