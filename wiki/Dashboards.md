# Dashboards

[dashboard.yaml](https://github.com/magikh0e/ha-kiai/blob/main/docs/dashboard.yaml) has
two screens and uses only built-in cards.

![The main screen with sensors, gates and activity](../docs/images/dashboard.png)

## Install it

1. **Settings → Dashboards → Add dashboard**, and start from scratch.
2. Open it, choose **Edit**, then **Raw configuration editor** from the menu.
3. Paste the file.
4. Under **Zones**, list your own zone panels. If you have none, that part stays hidden.
5. Change the entities under **Doors and windows**, **Gates and outbuildings**,
   **Motion**, **Hazards** and **All cameras** to yours. The `kiai` ones stay the same.

## The two screens

- **Main:** the alarm panel, your zones, every sensor, system health and the activity log.
- **Monitor:** a large live view that follows the action, with the alarm beside it. It
  suits a tablet on the wall. If a zone goes off, its own **Disarm** button appears.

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
