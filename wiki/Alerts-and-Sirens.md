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
| An entry door opened and the delay is running ("Disarm now") | High priority |
| Unconfirmed movement, a vehicle, too many wrong PINs, device problems while armed, lost alarm state | High priority |
| Armed with something skipped, armed again after an alarm, device problems while disarmed | Normal |

**Disarm now** disappears when you disarm in time. If you don't, the alarm alert takes its place.

To open your dashboard when you tap an alert, fill in **Dashboard to open from an alert** with
the end of its web address, such as `/kiai-security`.

On an iPhone, allow **critical alerts** for the Home Assistant app or alarms will stay
quiet on silent. If you use a camera, a picture follows the alert without a second sound.

In test mode every alert is marked **TEST** and has normal priority. Leak, smoke and gas
alerts keep high priority, because those are real whatever the alarm is doing.

The same sensor sends at most one movement alert a minute.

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
for a PIN. Stopping it does, if you have one set. If the alarm was armed, it arms again when
it times out.
