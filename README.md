# Tare

Local Home Assistant support for the **Lefu CF577** eight-electrode body-composition scale (sold under
several brand names, with the *Unique Health* app). Tare talks to the scale directly over Bluetooth. Nothing
is sent to the manufacturer, no account is needed, and the scale's WiFi is not used.

Tare is an independent project. It is not affiliated with, endorsed by or supported by Lefu.

## What you get

- **A device for the scale**: battery, last sync, a count of readings nobody claimed, and a *Sync now*
  button.
- **A device per person**: weight, heart rate, BMI, body fat, fat-free mass, body water, skeletal muscle,
  soft lean mass, protein, mineral, basal metabolic rate and ideal weight; fat and lean mass for each arm,
  each leg and the trunk; fat, fat-free and skeletal muscle indices; a body fat rating and a muscle rating
  with the kilograms that separate you from the healthy range; and, if you enter a waist measurement,
  visceral fat area and waist-to-height ratio. The ten raw impedances (each segment at 20 kHz and 100 kHz) are there too, as diagnostic
  sensors that are off by default.

Every numeric sensor is a measurement, so Home Assistant keeps long-term statistics and you get a history
graph per person per number.

## How it works

1. You add people in Home Assistant: name, sex, date of birth, height. Tare pushes each profile to the
   scale, including the name, which the scale shows on its screen.
2. To weigh in, step on, pick yourself with the scale's buttons and walk away. The scale stores the reading.
3. The scale advertises over Bluetooth while it is awake. Tare sees that, waits for the weigh-in to finish,
   connects through any Home Assistant Bluetooth adapter or ESPHome Bluetooth proxy, and downloads what the
   scale stored.
4. Body composition is computed in Home Assistant from the weight and the raw impedances, with published
   equations (see [Body composition](#body-composition)).

Tare keeps its own lossless record of every reading (weight, heart rate, ten impedances, the scale's
timestamp) in Home Assistant's `.storage`, and fires a `tare_reading` event for each new one, for
automations that want to forward readings elsewhere.

## Requirements

- Home Assistant 2026.2 or newer.
- A Bluetooth adapter or an ESPHome Bluetooth proxy with **active connections** enabled, in range of the
  scale.
- A Lefu CF577. Developed against hardware revision V1.5, firmware `127.305.303.520`.

## Install

**HACS:** search for *Tare* in HACS, download it and restart Home Assistant. If it is not in the list yet,
add `https://github.com/Biztactix-Ryan/ha-tare` as a custom repository (type *Integration*) first.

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
  The same screen lists every stored reading with its current owner, so one filed under the wrong person
  can be moved to the right one, or to nobody.
- **Readings arrive a minute or so after the weigh-in**, and a sensor's history shows the time it was
  collected. *Last measured* carries the time of the weigh-in itself.
- **Back-to-back weigh-ins are not independent.** The scale appears to reuse a person's recent impedance
  result when they step on again shortly afterwards.
- **The body-composition figures are not the ones on the scale's screen.** See
  [Body composition](#body-composition).
- *Remove unknown users from scale* (off by default) deletes profiles on the scale that Tare did not create,
  such as ones left by the vendor app. Their readings are collected first. The CF577 holds five profiles, so
  if it is full of old ones it refuses new people until this is pressed.

## Body composition

The scale measures weight and ten impedances. Everything else is calculated, and Tare does that calculation
itself, with equations from the published research literature:

| Figure | Source |
|---|---|
| Fat-free mass, body fat, body water | Sun et al., *Am J Clin Nutr* 2003;77:331-340 |
| Skeletal muscle | Janssen et al., *J Appl Physiol* 2000;89:465-471 |
| Mineral, protein | Brozek et al., *Ann N Y Acad Sci* 1963;110:113-140 (mineral is 6.8 % of fat-free mass; protein is what remains after water and mineral) |
| Basal metabolic rate | Katch-McArdle, from fat-free mass |
| Soft lean mass ("muscle mass") | Water plus protein: fat-free mass without its mineral |
| Fat mass index, fat-free mass index | Mass over height squared, as in Schutz et al., *Int J Obes* 2002;26:953-960 |
| Body fat rating, fat above healthy range | Gallagher et al., *Am J Clin Nutr* 2000;72:694-701: the body fat that corresponds to BMI 18.5, 25 and 30 for your sex and age |
| Skeletal muscle index, muscle rating, muscle below normal range | Janssen et al., *Am J Epidemiol* 2004;159:413-421 |
| Visceral fat area (needs waist) | Samouda et al., *Obesity* 2013;21:E41-E50: waist, age and BMI against CT scans |
| Waist-to-height ratio (needs waist) | Ashwell et al., *Obes Rev* 2012;13:275-286: 0.5 and above marks raised risk |
| Fat and lean mass per arm, leg and trunk | Tare's own split of the whole-body figures; see below |
| BMI, ideal weight | Weight over height squared; ideal weight is the weight at BMI 22 |

Those equations expect a whole-body resistance at 50 kHz, from the right hand to the right foot. Tare
estimates it by adding the right arm, trunk and right leg impedances, each interpolated between the scale's
20 kHz and 100 kHz readings.

Each person has a **Waist** number on their device. It is empty until you set it: measure midway between
the lowest rib and the top of the hip bone, and update it when it changes. A *Waist measurement* sensor
mirrors it, so Home Assistant keeps its history like any other measurement. Visceral fat area is in cm², the
unit CT scans report; the paper tests its equation against 130 cm² as the mark of excess. That equation was
built on a European sample.

How to read the ratings: the body fat rating uses ranges for African American and white adults (the paper
gives slightly higher ones for Asian adults, which Tare does not yet offer). The muscle cut-offs come from
a study of disability risk in people over 60, so for a younger adult "moderately low" is an early flag and
not a diagnosis. Published equations were developed with electrodes on the wrist and ankle of someone
lying down; a scale measures through the palms and soles of someone standing, which reads a little
higher, so fat-free mass and muscle are probably somewhat underestimated.

The per-segment figures are the reason to own an eight-electrode scale, and there is no standard published
equation for them, so Tare builds them from first principles. Lean tissue is what conducts, and a body
segment's conducting volume is proportional to its length squared over its impedance, so each segment gets
that share of the whole-body fat-free mass. Segment lengths, and the share of body weight each segment
carries, come from the standard anthropometric table in Winter, *Biomechanics and Motor Control of Human
Movement*. A segment's fat is its weight less its lean mass. The head is counted with the trunk, and
"lean mass" is everything that is not fat, bone included. This is the roughest part of the calculation:
read it for left-right balance and for change over time.

**These are not the numbers on the scale's screen.** The scale and its app use the manufacturer's own
unpublished formulas, which Tare does not contain. In the one weigh-in compared so far, the screen showed
32.8 % body fat and 49.2 % water, and Tare computed 37.3 % and 44.5 %. Weight and BMI are identical. The
manufacturer's body age and body score are not based on published research, so Tare does not report them,
and its visceral fat level is replaced by the waist-based figure above.

No formula turns a bathroom scale into a laboratory instrument. The figures are useful for following a
trend over weeks and months, as long as the formula stays the same, which is why Tare stores the raw
impedances for every reading: figures can be recalculated from them at any time.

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
