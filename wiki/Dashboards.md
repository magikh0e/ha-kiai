# Dashboards

[dashboard.yaml](https://github.com/magikh0e/ha-kiai/blob/main/docs/dashboard.yaml) has
three screens and uses only built-in cards.

![The Alarm screen with zones and activity](../docs/images/dashboard.png)

## Install it

1. **Settings → Dashboards → Add dashboard**, and start from scratch.
2. Open it, choose **Edit**, then **Raw configuration editor** from the menu.
3. Paste the file.
4. Change the `kiai_lab`, `kiai_grow_room` and `kiai_outbuildings` panels to your own zones.
   If you have none, those parts stay hidden.
5. Change the entities under **Doors and windows**, **Gates and outbuildings**,
   **Motion**, **Hazards** and **All cameras** to yours. The other `kiai` ones stay the same.
6. Put the dashboard's address, such as `/kiai-security`, in Kiaʻi's options under **Alerts,
   voice, lights and sirens**, so tapping an alert opens it.

## The three screens

- **Alarm:** the alarm panel, your zones, system health and the activity log.
- **Monitor:** a large live view that follows the action, with the alarm beside it. It
  suits a tablet on the wall.
- **Sensors:** every sensor and when it last changed.

On the first two, the box at the top says what needs attention: a hazard, an alarm and which zone to
disarm, how long you have left, what isn't protected, and which zones are still armed. If a
zone goes off, its own panel with a **Disarm** button appears below the house's.

If something is open, **Home anyway**, **Night anyway** and similar buttons appear. They and
the zones' **Arm** buttons can't ask for a PIN, so they don't work if you turned on **Ask for
a PIN to arm**. **Disarm** can ask for one.

## Building your own

These two cards are enough for a small screen:

```yaml
type: alarm-panel
entity: alarm_control_panel.kiai
```

```yaml
type: picture-entity
entity: camera.kiai_live_view
camera_view: live
show_state: false
```
