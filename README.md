# Southern Thermostat

A Home Assistant integration that adds a fan timer to any thermostat.

Pick a thermostat you already have in Home Assistant, and Southern Thermostat adds a new thermostat that controls it, plus a fan timer. Start the timer and the fan runs for as long as you choose. When the timer ends, the fan goes back to the mode it was in before, such as Auto.

You no longer need a timer helper and automations for each thermostat.

## What you get

For each thermostat you add:

| Entity | What it does |
| --- | --- |
| Thermostat (`climate`) | Shows and controls the original thermostat: modes, temperatures, fan and presets. Its attributes show whether the fan timer runs, when it ends, and the fan mode it goes back to. |
| Fan timer (`switch`) | Turn on to run the fan for the set duration. Turn off to stop early and put the fan mode back now. |
| Fan timer duration (`number`) | How many minutes the fan runs when you turn on the Fan timer switch. |
| Fan timer ends (`sensor`) | When the running timer ends. |

These show up on the original thermostat's device page.

## How the timer behaves

- **Start:** remembers the current fan mode, then sets the fan mode that runs the fan (for example On, or Low on Z-Wave thermostats whose modes are Auto low and Low). Setup suggests one based on your thermostat's fan modes.
- **End:** puts the fan mode back to what it was before the timer started.
- **Start again while it runs:** restarts the timer with the new duration, and still goes back to the fan mode from before the first start.
- **Change the fan mode yourself while it runs** (in Home Assistant or at the thermostat): the timer stops and leaves the fan as you set it.
- **Home Assistant restarts:** the timer carries on. If it ran out while Home Assistant was stopped, the fan mode is put back as soon as Home Assistant starts.
- **Thermostat offline when the timer ends:** the fan mode is put back when it comes back online.

## Install

### With HACS

1. In HACS, open the menu in the top right and choose **Custom repositories**.
2. Add `https://github.com/jlusky/app-southernthermostat` with the type **Integration**.
3. Find **Southern Thermostat** in HACS and download it.
4. Restart Home Assistant.

### Manually

Copy `custom_components/southern_thermostat` into the `custom_components` folder of your Home Assistant configuration, then restart Home Assistant.

## Set up

1. Go to **Settings > Devices & services > Helpers**, select **Create helper**, and choose **Southern Thermostat**.
2. Pick the thermostat to add a fan timer to. Its fan must support fan modes.
3. Choose the fan mode that runs the fan, and the default timer duration.

By default, the original thermostat entity is hidden so that only the new one shows on dashboards. It keeps working, and it is unhidden if you delete the Southern Thermostat. To change this, or the fan mode the timer uses, select **Configure** on the Southern Thermostat helper.

Repeat for each thermostat.

## Actions

### `southern_thermostat.start_fan_timer`

| Field | Required | Description |
| --- | --- | --- |
| `duration` | No | How long the fan runs. Defaults to the Fan timer duration entity. |
| `fan_mode` | No | Fan mode to run in. Defaults to the one chosen during setup. |

```yaml
action: southern_thermostat.start_fan_timer
target:
  entity_id: climate.upstairs_thermostat
data:
  duration: "00:45:00"
```

### `southern_thermostat.cancel_fan_timer`

| Field | Required | Description |
| --- | --- | --- |
| `restore` | No | Put the fan mode back now. Defaults to true. Set to false to leave the fan as it is. |

## Dashboard example

```yaml
type: thermostat
entity: climate.upstairs_thermostat
features:
  - type: climate-fan-modes
```

Buttons for common durations:

```yaml
type: horizontal-stack
cards:
  - type: button
    name: 15 min
    icon: mdi:fan-clock
    tap_action:
      action: perform-action
      perform_action: southern_thermostat.start_fan_timer
      target:
        entity_id: climate.upstairs_thermostat
      data:
        duration: "00:15:00"
  - type: button
    name: 2 hours
    icon: mdi:fan-clock
    tap_action:
      action: perform-action
      perform_action: southern_thermostat.start_fan_timer
      target:
        entity_id: climate.upstairs_thermostat
      data:
        duration: "02:00:00"
  - type: button
    name: Stop
    icon: mdi:fan-off
    tap_action:
      action: perform-action
      perform_action: southern_thermostat.cancel_fan_timer
      target:
        entity_id: climate.upstairs_thermostat
```

The timer entities:

```yaml
type: entities
entities:
  - switch.upstairs_thermostat_fan_timer
  - number.upstairs_thermostat_fan_timer_duration
  - sensor.upstairs_thermostat_fan_timer_ends
```

## Development

Tests use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) and run on Linux or macOS:

```bash
pip install -r requirements_test.txt
pytest
```
