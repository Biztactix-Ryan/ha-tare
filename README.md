# Tare

Local Home Assistant support for the **Lefu CF577** eight-electrode body-composition scale (sold under
several brand names, with the *Unique Health* app). Tare talks to the scale directly over Bluetooth. Nothing
is sent to the manufacturer, no account is needed, and the scale's WiFi is not used.

Tare is an independent project. It is not affiliated with, endorsed by or supported by Lefu.

## What you get

- **A device for the scale**: battery, last sync, a count of readings nobody claimed, and a *Sync now*
  button.
- **A device per person**: weight, heart rate, BMI, body fat, body water, muscle, skeletal muscle, bone,
  protein, basal metabolic rate, visceral fat level, body score, body age and fat and muscle for each arm,
  each leg and the trunk. The ten raw impedances are there too, as diagnostic sensors that are off by
  default.

Every numeric sensor is a measurement, so Home Assistant keeps long-term statistics and you get a history
graph per person per number.

## How it works

1. You add people in Home Assistant: name, sex, date of birth, height. Tare pushes each profile to the
   scale, including the name, which the scale shows on its screen.
2. To weigh in, step on, pick yourself with the scale's buttons and walk away. The scale stores the reading.
3. The scale advertises over Bluetooth while it is awake. Tare sees that, waits for the weigh-in to finish,
   connects through any Home Assistant Bluetooth adapter or ESPHome Bluetooth proxy, and downloads what the
   scale stored.
4. Body composition is computed in Home Assistant from the weight and the raw impedances.

Tare keeps its own lossless record of every reading (weight, heart rate, ten impedances, the scale's
timestamp) in Home Assistant's `.storage`, and fires a `tare_reading` event for each new one, for
automations that want to forward readings elsewhere.

## Requirements

- Home Assistant 2026.2 or newer.
- A Bluetooth adapter or an ESPHome Bluetooth proxy with **active connections** enabled, in range of the
  scale.
- A Lefu CF577. Developed against hardware revision V1.5, firmware `127.305.303.520`.

## Install

**HACS:** add this repository as a custom repository (type *Integration*), install *Tare*, restart Home
Assistant.

**Manually:** copy `custom_components/tare` into your `config/custom_components/`, restart.

Then step on the scale briefly to wake it. Home Assistant offers it as a discovered device. Add people from
the integration's page.

## Good to know

- **Use Tare or the vendor app, not both.** The scale takes one Bluetooth connection at a time and holds a
  limited number of user profiles.
- **Pick yourself on the scale before weighing.** Readings the scale cannot attribute to a person are still
  collected, and counted under *Unassigned readings*, but do not update anyone's sensors. The same goes for
  weigh-ins made under a profile that was on the scale before Tare. To hand them to a person, press
  **Configure** on the scale in the Tare integration page, tick the readings and choose who they belong to.
- **Readings arrive a minute or so after the weigh-in**, and a sensor's history shows the time it was
  collected. *Last measured* carries the time of the weigh-in itself.
- **Back-to-back weigh-ins are not independent.** The scale appears to reuse a person's recent impedance
  result when they step on again shortly afterwards.
- **Body age** comes from the same calculation as the other figures, and in the one comparison made so far it
  differed from what the scale's own screen displayed. The other figures matched the screen.
- Body-composition figures from any consumer scale are estimates. They are useful for following a trend.
- *Remove unknown users from scale* (off by default) deletes profiles on the scale that Tare did not create,
  such as ones left by the vendor app. Their readings are collected first. The CF577 holds five profiles, so
  if it is full of old ones it refuses new people until this is pressed.

## Other models, and reporting problems

Tare is developed against one model. Lefu makes a family of scales that appear to share the protocol, and
reports from other models are how they get supported.

**To try a scale Tare does not list:** add the integration by hand (Settings → Devices & services → Add
integration → Tare). Devices marked *Untested* are other Bluetooth devices nearby; pick your scale, wake it,
and press *Sync now* on its device page. It may fail, and a failure is still useful.

**To report it, or any problem:**

1. On the integration's page, turn on *Enable debug logging*.
2. Wake the scale, press *Sync now*, and if possible do one weigh-in and sync again.
3. Use *Download diagnostics* on the same page, and turn debug logging off again (which downloads the log).
4. Open an issue with both files and the model name printed on the scale.

The diagnostics file contains the scale's advertisement, its Bluetooth service table, its model, hardware and
firmware strings, and every frame exchanged in recent sessions. **Removed from it:** the scale's address and
serial, people's names and dates of birth, and the profiles sent to the scale. **Not removed:** the readings
themselves — weights, heart rates and impedances are in the frames, because they are what has to be decoded.
Age, sex and height are included for the same reason. Read the file before you post it.

## Development

```sh
python -m pytest tests       # protocol and body-composition tests; no Home Assistant needed
python -m pytest tests_ha    # the integration inside a test Home Assistant
                             # (needs pytest-homeassistant-custom-component)
```
