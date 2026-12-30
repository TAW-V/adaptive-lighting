---
icon: lucide/chart-spline
---

# Timelines

By default the brightness and color of your lights follow the sun, shaped by the options of a profile.
A **timeline** lets you see and change that curve, and use your own points for a part of the day.
Brightness and color temperature each have their own track in it: changing one never changes the other.
Everything else about the profile stays the same, such as adapting lights the moment they turn on, manual control, `autoreset_control_seconds`, sleep mode and the switches for brightness and color.

Profiles without a timeline work exactly as before.

## The editor

Administrators find **Light timelines** in the sidebar.
Choose **Create timeline** for a profile and press **Save**: that is all it takes for a timeline that does exactly the same as before, including the evening and the `sleep_mode_scene`.
Nothing changes on your lights until you press **Save**.

- Two charts under each other show the brightness and the temperature of the same day.
- Drag a point sideways to change its time and up or down to change its value. It keeps to one direction until you clearly go the other way too. On a phone, hold a point for a moment first; a selected point moves at once.
- Arrows around the selected point show in which directions it can go. The arrow keys work too (with Shift: smaller steps), and every time and value has an exact field.
- **Add** or a double-click on an empty spot adds a point to that track.
- **Show on lights** shows the selected point on the real lights while you edit it, **Play day on lights** a whole day in a minute. Both also turn on lights that are off, and return every light to how it was when you stop.
- In the overview, select a point to change it together with the same moment in other rooms.

## The sun curve

A new timeline is one **Sun curve** for the whole day, in both tracks.
It uses the calculation of Adaptive Lighting itself with the settings of the profile, so the lights do the same as without a timeline: through the year, when they turn on, at the start and end of the scene, and with manual control.

Each track has only the settings that matter for it: lowest and highest value, the shape (default, linear or tanh) with its times, and the evening.
The sunset, the sunrise and the night with its scene are the same for both tracks and have their own card.
A changed setting only counts in this timeline; the options of the profile stay as they are, and settings you didn't change keep following them.
**Use the profile's settings** undoes the changes of a card.

The chart shows the moments of the curve, which are settings too. Select one to see which, and what its time depends on.

To do something else for a part of the day, add points. The sun curve goes on until the first one; another point with **Sun curve** goes back to it.
**Turn into own points** replaces the curve of one track by points you can move freely. This is an approximation; the editor says how close it is before you choose.
**Sun curve all day** goes back to the curve for one track, **Start over like the profile** for the whole timeline.

## Points

The time of a point depends on:

| Choice | Meaning |
| --- | --- |
| Clock | A fixed time |
| Sunrise, Sunset | Some minutes before or after it. **More** has dawn, solar noon, dusk and a height of the sun |
| Point | Some minutes before or after another point, also one of the other track, a scene or a moment of the sun curve. It moves along |

A point that depends on another one stays on the same day. Points can't depend on each other in a circle, and if you delete a point, the ones that depended on it keep their time.

| Setting | Meaning |
| --- | --- |
| Seasons | 100 % follows the sun, 0 % is the same time all year |
| Limits | Never before or after a time |
| Blend | Changes gradually from the previous point |
| Fade | Keeps the previous value, and changes in the last minutes |
| Pace | Evenly, slow at the start or end, or the `tanh` shape of Adaptive Lighting |
| Turn on the lights | Also turns on lights that are off. Without it, only lights that are on change |

A point sets its value for all lights or for one light separately. A color belongs to the temperature track.

## Scenes

A scene sets both the brightness and the color, so it is one item across both tracks. It can also be a script.
It works like `sleep_mode_scene`: the scene keeps the lights until the next point of one of the tracks (the other then keeps what the scene showed until its own next point), is only applied to lights that are on, is checked and sent again if a light missed it (`sleep_mode_scene_verify_retries`), and skips manually controlled lights.
A light that turns on in the meantime gets its state in the scene.
A script always runs as a whole, and is not run by **Show on lights**.

While the lights follow points with their own values or a scene, `transition_until_sleep` and `sleep_mode_scene` only apply to sleep mode. In a sun curve they work as always.

## Days and automations

A profile can have several timelines, for example for the weekend; every day of the week belongs to one of them.
The `select` entity of a profile with timelines chooses between the days of the week, always the same timeline, or the sun curve:

```yaml
action: select.select_option
target:
  entity_id: select.adaptive_lighting_living_room_timeline
data:
  option: Weekend # or: Automatic, Sun curve
```

## Good to know

- A light can't be off at a point. Use a scene for that.
- The `intensity` number of a profile also dims its timeline.
- If two points of a track would meet on some days of the year, the first one stays just before the second; the editor warns about it.
- After a scene or a sun curve, a blend takes at most 30 minutes, otherwise it would not be shown.
- Lights can't fade toward the scene of a sun curve. If it is active when a point starts the curve, the scene starts at that moment, with its own transition.
- Timelines of a version with one track are converted automatically and do the same as before. Their file is kept as it was, so an older version still finds it, without later changes.
