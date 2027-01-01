# Alerts and Sirens

## The order things happen

1. **Phones**, at once.
2. **Voice and flashing lights**, after 5 seconds.
3. **Sirens**, after 15 seconds.

You can change both delays. The gap gives you time to stop a false alarm. Disarming stops
everything and puts lights and speaker volume back how they were. If one device fails, the
others carry on. That holds after a restart or power cut too. A speaker or light that is offline
when the alarm ends is put back when it returns.

## Phones

A phone appears in the list once it has the Home Assistant app with notifications on.

| What happened | Kind of alert |
|---|---|
| Alarm, or a hazard | Critical, meant to be heard on silent |
| An entry door opened and the delay is running ("Disarm now") | High priority |
| Unconfirmed movement, a vehicle, too many wrong PINs, device problems while armed, lost alarm state | High priority |
| Not armed because something is open | High priority |
| Back after an [outage](Staying-Online.md), with something armed or newly open | High priority |
| Armed with something skipped, armed again after an alarm, device problems while disarmed, back after any other outage | Normal |

**Disarm now** disappears when you disarm in time. If you don't, the alarm alert takes its place.

### Buttons on alerts

Press and hold an alert, or swipe it down, to see its buttons.

| Button | On | What it does |
|---|---|---|
| **Silence** | Alarm | Stops sirens, voice and lights. The alarm stays on until you disarm it, and every phone is told who silenced it. Only there if you have something that makes noise or light |
| **Panic** | Disarm now, movement, vehicle | Sounds the alarm in that zone |
| **Arm now** | Everyone has left | Arms whatever isn't armed yet |
| **Arm anyway** | Not armed | Arms without the sensors the alert names. If something else is open by then, you get a new alert instead |

There is no disarm button, because disarming can need your PIN. Tap the alert to open your
dashboard.

- **Silence** needs an unlocked phone, on iPhones and on Android 12 or later. It does not ask
  for a PIN. A new alarm, in any zone, is heard again.
- **Panic** works from the lock screen, so you can reach it quickly.
- The arming buttons are left out if arming takes a PIN.
- Buttons stop working after an hour, and only count from someone who may control the alarm.
  You are told if a tap did nothing because the alert was too old.

If an automation tries to arm and something is open, phones get a **Not armed** alert. When you
arm from the dashboard, the dashboard tells you instead.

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
