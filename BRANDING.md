# Channel name and branding

## Name

**Wraeclast War Room** (Dom's pick, locked 2026-12-17). The War Table was the
earlier pick and is the alternate. It says what the channel is, a room where
the castle war gets read every day, and stays clear of GGG's trademarks
(Wraeclast is the setting, not the game's name). Put "Path of Exile 2" in
titles and tags instead, where search picks it up.

Handle ideas: @WraeclastWarRoom, then @WarRoomPoE or @WraeclastWar as
fallbacks. Check each is free on YouTube, X and TikTok before settling.

Where the name is spoken: every episode opens "This is the Wraeclast War
Room." The daily outro is "That's today from the War Room." and the weekly
outro is "That's the week in the War Room."

## Logo

Dom's Wraeclast War Room logo (sent 2026-12-17) is the channel's logo. It
replaced his earlier War Table logo, which is retired and no longer used
anywhere. The logo is a round dark badge with an open parchment map, the
name in cream serif capitals, and three banners above the map (red lion,
gold tower, teal fleur-de-lis) that line up with the three factions, so the
logo's colors are the faction colors everywhere else.

Dom's file is kept unchanged as `assets/brand/logo_original.png`.
Every export is cut to the round badge so soft corners drop out.

## Look

Pulled from the logo. Faction colors are a touch brighter than the logo's
banners so they stay vivid when inked onto the parchment map.

| Role | From the logo | Hex |
|---|---|---|
| Background | badge ink | `#0D0C0A` |
| Panels | dark leather | `#1A1712` |
| Text | lettering parchment | `#E6CFA3` |
| Secondary text | faded parchment | `#A8946F` |
| Accent and frames | gold trim ring | `#C99A55` |
| Alerts and sieges | blood crimson | `#C0262F` |
| Karui | lion banner red | `#B4402A` |
| Maraketh | tower banner gold | `#D49A3C` |
| Ezomyte | fleur-de-lis banner teal | `#3C8478` |

The three faction colors differ in lightness as well as hue (gold lightest,
teal middle, red darkest), so they stay apart for viewers with common color
blindness.

Fonts: Cinzel Bold for titles (free, Google Fonts), which is close to the
logo's lettering, and Inter SemiBold for numbers and labels. Both read well
at phone size.

Motifs: parchment, inked borders, dashed roads, keep icons, crossed swords for
sieges, a crimson halo for blood moons, a compass rose. Avoid GGG logos and
game art in branding.

## Assets in `assets/brand/`

They were built from `logo_original.png` by a brand script that is not in
this repo yet; it arrives with the rendering phase.

- `logo_original.png`: Dom's file, unchanged.
- `logo_round.png` (1200x1200): the badge with a transparent outside. Used as
  the stamp beside the name in every video header and chart card.
- `logo_square.png` (1200x1200): the badge on flat ink, no gray corners.
- `avatar.png` (800x800): the YouTube profile picture (YouTube shows it as a
  circle, so the badge fits exactly).
- `banner.png` (2560x1440): the war map behind the logo and name, with
  everything important inside the all-devices safe area (middle 1546x423).

## Formats and rhythm

- **Daily Short** (vertical, under 60 seconds): hook, sped-up map, one or two
  spotlights, the numbers, the longest hold.
- **Weekly recap** (horizontal, 2 to 3 minutes): the same beats with a longer
  timelapse and up to three falls.
- **Community post**: `card_map.png` or `card_swings.png` with a poll, for
  example "Which banner breaks first this week?"

Thumbnail formula: one big number in a faction color ("+14"), a cropped map,
three words at most ("Ezomytes surge").

Voice: a calm war chronicler. Short sentences, factual, no hype words. Say
"according to the feed" when a number could surprise people.

## Before any money

Monetization, sponsors, memberships or paid anything wait for written approval
from Grinding Gear Games under their fan project terms (Terms of Use,
section 22). Keep "Unofficial fan project" in the channel description and on
every video.
