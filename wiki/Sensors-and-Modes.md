# Sensors and Modes

## Roles

| Role | Watched in | When it trips |
|---|---|---|
| **Entry doors** | Every armed mode | Starts the entry delay. In home mode the delay is 0 by default, so it alarms at once |
| **Windows and other openings** | Every armed mode | Alarm at once |
| **Interior sensors** | Away and vacation | An alert first, then an alarm when a second device confirms |
| **Hazard sensors** | Always, even disarmed | Critical phone alert and a spoken warning, no siren |
| **Vehicles** | Every armed mode | Phone alert only |

A few that are easy to get wrong:

- **Gates and garage doors** you arrive through are entry doors.
- **Sheds and outbuildings** work best as a [zone](Zones.md) with their door as an entry
  door, so you get time to disarm. Without zones, put them under windows and other openings.
- **Inside doors** are interior sensors.

## Modes

| Mode | Exit delay | Interior sensors |
|---|---|---|
| Home | None | Ignored |
| Night | None | Ignored |
| Away | Yes | Watched |
| Vacation | Yes | Watched |

With [zones](Zones.md), each part of the property can be in a different mode.

## Confirming movement

With **Confirm movement with a second sensor** on, the first interior sensor only alerts
your phone. The alarm sounds if a different device also trips within two minutes. One
flaky motion sensor can't wake the street that way.

If you only have one interior sensor, turn this off. Otherwise movement alone will never
sound the alarm. Each [zone](Zones.md) has its own setting for this, off by default.

## Arming with something open

By default Kiaʻi refuses to arm and tells you what is open or offline. When you're leaving
in away or vacation mode, an open entry door is fine, since you're about to walk out of it.

To arm anyway, use **Force home** or **Force night** on the example dashboard, or
`kiai.arm` with `force: true`. Skipped sensors are listed as not protected, and an open
one is protected again as soon as it closes once.

## After an alarm

The alarm sounds for five minutes by default, then arms itself again. It survives a Home
Assistant restart, including in the middle of an alarm.
