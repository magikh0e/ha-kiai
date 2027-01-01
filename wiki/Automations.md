# Automations

## Entities

| Entity | Useful for |
|---|---|
| `alarm_control_panel.kiai` | State, plus `mode`, `triggered_by`, `not_protected`, `test_mode`, and `until` during a delay |
| `alarm_control_panel.kiai_<zone>` | The same, for one [zone](Zones.md) |
| `binary_sensor.kiai_ready_to_arm` | On when nothing is in the way. Lists `open`, `offline` and the `modes` that can be armed |
| `button.kiai_arm_anyway` | There for two minutes after arming was refused. Arms without what was in the way |
| `binary_sensor.kiai_problem` | On when a device is offline or low on battery |
| `binary_sensor.kiai_hazard` | On while a leak, smoke or gas sensor is on |
| `sensor.kiai_countdown` | When the exit or entry delay runs out |
| `sensor.kiai_last_event` | The last 20 events in `history` |
| `sensor.kiai_pictures` | How many pictures are saved. The newest six occasions are in `latest`, with links that work for two hours |
| `switch.kiai_test_mode` | Can only be changed while everything is disarmed. With PINs, turn it on in Kiaʻi's settings or with `kiai.set_test_mode` |
| `camera.kiai_live_view` | `source`, `sensor` and `since` |

## Actions

```yaml
action: kiai.arm
data:
  mode: night      # home, night, away or vacation
  force: true      # skip anything open or offline
```

That arms the house, and the zones follow. Add `panel: alarm_control_panel.kiai_lab` to arm
only that zone.

```yaml
action: kiai.test_output
data:
  output: phones   # phones, voice, lights or siren
```

The standard `alarm_control_panel` actions work too.

## Events

Everything Kiaʻi logs also fires `kiai_event`, with `kind`, `message`, `entity_id`, `zone`,
`time` and `test_mode`.

| Kind | Meaning |
|---|---|
| `arming`, `armed`, `disarmed` | What they say |
| `rearmed` | The alarm timed out and armed itself again |
| `pending` | An entry door opened, waiting for you to disarm |
| `triggered` | The alarm went off |
| `activity` | Another sensor tripped during an alarm |
| `unconfirmed` | Movement from one sensor only |
| `late_open` | A sensor came back online already open |
| `hazard`, `hazard_clear` | Leak, smoke or gas |
| `vehicle` | A vehicle sensor changed while armed |
| `health` | A device is offline or low on battery |
| `silenced` | Someone silenced the alarm from a phone. It is still on |
| `outage` | Kiaʻi is back after a power cut, crash or long shutdown |
| `lockout` | Too many wrong PINs |
| `test_mode` | Test mode was changed |

## Examples

Arm at 11 PM, and say so if something is open:

```yaml
alias: Arm at night
triggers:
  - trigger: time
    at: "23:00:00"
conditions:
  - condition: state
    entity_id: alarm_control_panel.kiai
    state: disarmed
actions:
  - if:
      - condition: state
        entity_id: binary_sensor.kiai_ready_to_arm
        state: "on"
    then:
      - action: kiai.arm
        data:
          mode: night
    else:
      - action: notify.mobile_app_your_phone
        data:
          message: The alarm is not armed. Something is open or offline.
```

`Ready to arm` goes off if any door, gate or window is open, or any sensor is offline. That
includes interior sensors, which night mode doesn't use, and every zone. If you set **Ask
for a PIN to arm**, add `code` to the action. That puts the PIN in your automation in plain
text, so a PIN limited to one zone is safer.

Turn the outside lights on when a gate starts the entry delay:

```yaml
alias: Light the way in
triggers:
  - trigger: event
    event_type: kiai_event
    event_data:
      kind: pending
actions:
  - action: light.turn_on
    target:
      entity_id: light.lanai_lights
```

I'd avoid automations that disarm. Kiaʻi never disarms by itself, and a phone that looks
like it's home isn't proof that you are.
