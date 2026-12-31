# Troubleshooting

## It won't arm

The error says what is open or offline. Close it, or arm anyway with `force: true`. If a
sensor shows as open when it's shut, look at that sensor in Home Assistant first.

With [zones](Zones.md), arming the house also checks the zones that follow it. The error
names the zone.

## A zone didn't change with the house

- It's set to **Leave as it is** for that mode, or it was already armed that way.
- It was sounding or in its entry delay. Those are left alone.
- It was already armed, and you didn't enter a PIN that works there. Changing an armed zone
  needs one, even to a stronger mode.

## Nothing sounded or flashed

Check **Test mode**. While it's on, only phones are used. To try an output for real, run
`kiai.test_output`.

## No alert on my phone

1. Is the phone ticked under **Alerts, voice, lights and sirens**?
2. Send yourself a message with its `notify.mobile_app_…` action. If that doesn't arrive,
   the problem is the app or the phone, not Kiaʻi.
3. If the phone isn't in the list, open the Home Assistant app, allow notifications, and
   restart Home Assistant.

## Movement never sets off the alarm

- Interior sensors only count in away and vacation modes.
- With movement confirmation on, two different devices have to trip. Two sensors inside
  one device count as one.

## The live view says "No picture"

The camera is off, unplugged or not answering. Open that camera by itself in Home
Assistant. If it works there, check it's picked under **Cameras and privacy**.

## The live view shows the wrong camera

Check the areas. The camera and the sensor have to be in the same one.

## The Problem sensor is on

The dashboard names the devices, and so do its `offline` and `low_battery` attributes. It can come on for a moment
after a restart while devices connect.

## Wrong PIN

"This PIN does not work for" a zone means the PIN is right but limited to other zones.

Five wrong PINs within an hour lock that user out for a minute and alert your phones. Each
further lockout lasts twice as long, up to an hour. Someone else can still disarm from their
own account.

## "Alarm state lost"

Home Assistant couldn't read what Kiaʻi had saved, usually after a power cut. Kiaʻi is then
disarmed, and may be in test mode. Check test mode, then arm it again.

## Still stuck?

Ask in [Q&A](https://github.com/magikh0e/ha-kiai/discussions/categories/q-a), or open an
[issue](https://github.com/magikh0e/ha-kiai/issues) for a bug. **Settings → Devices &
services → Kiaʻi → Download diagnostics** helps. Read it first and remove anything you'd
rather not share, and never post camera pictures or PINs.
