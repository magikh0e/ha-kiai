# Alerts and Sirens

## The order things happen

1. **Phones**, at once.
2. **Voice and flashing lights**, after 5 seconds.
3. **Sirens**, after 15 seconds.

You can change both delays. The gap gives you time to stop a false alarm. Disarming stops
everything and puts lights and speaker volume back how they were. If one device fails, the
others carry on.

## Phones

A phone appears in the list once it has the Home Assistant app with notifications on.

| What happened | Kind of alert |
|---|---|
| Alarm, or a hazard | Critical, meant to be heard on silent |
| Unconfirmed movement, a vehicle, too many wrong PINs | High priority |
| Armed with something skipped, armed again after an alarm, device problems | Normal |

On an iPhone, allow **critical alerts** for the Home Assistant app or alarms will stay
quiet on silent. If you use a camera, a picture follows the alert without a second sound.

In test mode every alert is normal priority and marked **TEST**.

## Voice

Speakers need a text-to-speech engine as well. Voice assistants don't. A local engine
keeps talking when the internet is down.

## Lights

Lights that can change colour flash red. The others flash on and off.

## Sirens

Pick a siren entity, or a switch that powers one. Kiaʻi turns it on again every so often
while the alarm sounds, because some sirens stop by themselves.

## Panic

The panic button is the standard `alarm_control_panel.alarm_trigger` action. It never asks
for a PIN. Stopping it does, if you have one set.
