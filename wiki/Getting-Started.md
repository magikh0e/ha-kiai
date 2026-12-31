# Getting Started

## Install

1. Copy `custom_components/kiai` into `/config/custom_components/`, or add the repository
   to HACS as a custom integration repository.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Kiaʻi**.

## Pick your sensors

Kiaʻi suggests a role for each sensor. Check them before you submit, because a wrong role
is the most common cause of a false alarm. An inside door, such as a bedroom door, belongs
under **Interior sensors**. [Sensors and Modes](Sensors-and-Modes.md) explains each role.

## Then the rest

Use the gear icon on the Kiaʻi page. I'd do it in this order:

1. **Alerts, voice, lights and sirens:** at least one phone.
2. **Cameras and privacy**, if you have cameras. Set their areas too, see
   [Cameras and Live View](Cameras-and-Live-View.md).
3. **Delays and arming:** the defaults are 30 seconds to leave and 20 to disarm.
4. **PINs:** add one for each person, six digits or more. Once there is one, disarming always needs one.
5. **Device health** and **When everyone leaves**, if you want them.

## Test, then go live

Kiaʻi starts in **test mode**. Phones get normal notifications marked **TEST**, and
nothing sounds, flashes or takes snapshots.

1. Run the `kiai.test_output` action once for each output you use. It works in test mode.
   The siren sounds for about two seconds and lights flash red three times.
2. Live with it for a few days. Arm it, open doors, walk around, and read the activity log.
3. Disarm, then turn **Test mode** off. If you have PINs, turning it back on takes one
   that works in every zone. Do it in Kiaʻi's settings, under **Test mode**.
4. Tell everyone in the house, then set it off once for real.
