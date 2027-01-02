# Changelog

## 1.6.0 — 2027-01-02

- **Concerts.** Five new scenes with a stage, a light show and crowds of 930 to almost 3,600 who hear the music: a house club, a hard rock stage, a stadium, a festival and an alien planet. They find the beat and jump, clap, punch the air or bang their heads to it. In a quiet passage the phones come out, and when the beat returns the flames, cannons, confetti or fireworks go off. Cameras cut between the back of the room, the stage and the view into the crowd, always on a beat.
- `B`, or **concert** on the stage, goes to the concert you last used and back. `V` steps through the five. Click the stage to set something off.
- **Every venue has its own crowd.** The club wears sequins and LED glasses. The rock crowd has long hair, denim, a circle pit and crowd surfers. The stadium comes in the colours of two sides, and the festival in tie-dye and straw hats, with friends on shoulders. Four kinds of aliens fill the planet, and the saucers over it lift a few of them up when the beat returns.
- **The lanterns glow.** In *Lanterns* the flame inside the paper never showed. It does now.

## 1.5.0 — 2026-12-31

- **Omaamp is open source**, under the MIT licence. `THIRD-PARTY.md` names what others made.
- **One command to install it**, on Omarchy and on a Mac: `npm install -g omaamp && omaamp`. It lives in your own folder and asks for a password only when system libraries are missing.
- **It keeps itself up to date.** Once a day it looks for a newer version, checks that it is signed and that it starts here, and uses it from the next start. A version that will not open is taken back by itself. `omaamp update`, `omaamp rollback` and `omaamp uninstall` do it by hand; Menu → Updates turns it off. A copy from pacman is left alone and only tells you.
- **On a Mac, what was missing**: the equalizer, on the Spotify app's sound alone; the scene live to the music, or through the microphone when a speaker plays; choosing the output, Bluetooth and AirPlay; pausing for calls; media keys and Now Playing; and a menu bar item. The sound needs macOS 14.2 and your permission, once. All of this is new and not yet tried with real music; the app is not signed with an Apple Developer ID yet.
- The scene on a Mac runs at up to twice the frame rate.
- The fixed looks have new colours and are called Night and Day.
- Which outputs have an amplifier after them can be set with `amp_devices` in `prefs.json`.

## 1.4.1 — 2026-12-30

- Fixed: the main menu (☰ or `F10`) did not open since 1.2.0. A test now builds every menu.

## 1.4.0 — 2026-12-30

- **An installer for Omarchy**, one file: `bash omaamp-1.4.0-omarchy.sh`. It installs the package and what it needs, sets up the desktop, adds the Spotify app if it is missing, and opens Omaamp at the Spotify setup. `--uninstall` takes it out again.
- **Omaamp for macOS** (Apple Silicon, macOS 13 or newer), as a disk image: the same player, library, speakers and 3D scenes, drawn by Metal. Not there: the equalizer, the live and room modes of the scene, Bluetooth and AirPlay outputs, pausing for calls, and the bar widget. Those need Omarchy.
- **A cleaner Spotify setup.** One redirect address instead of two and one consent, with everything to paste ready to copy. It says whether the Spotify app is here, takes a Client ID you copied by itself (Omarchy), greets you by name, and explains what to do when an account is refused. A Client ID you already use on another computer works.
- Omaamp asks Spotify for less: what it needs to read your library and control playback, no longer for the right to change playlists. The hidden engine sign-in is gone, except for those who chose the engine as their player.

## 1.3.0 — 2026-12-30

- **Tabs in the search**: all, songs, albums, artists and playlists, above the results, so there is no more scrolling past songs to reach an album. Click them, or press Tab and Shift+Tab while typing. Wide tiles show how many there are of each.
- *All* is now an overview with the best few of every kind. The tabs show more than the search did before: up to 200 of your own songs, and everything Spotify returned.

## 1.2.0 — 2026-12-30

- **Chill scenes**, for when the player stays on screen while you work: northern lights, a moonlit tide, a planet with rings and rising lanterns. They are still 3D and still hear the music, but only over seconds. Nothing flashes, shakes or follows the beat, a new cover dissolves in place, and the meters and border light slow down with them.
- `Z`, or **chill** on the stage, switches between chill and party and remembers the last scene of each. `V` and the automatic change stay within the kind you chose.
- Chill scenes draw at most 30 pictures a second.
- Fixed: with **Frames** set to 30 a second, the stage stayed empty after starting Omaamp or bringing it back.

## 1.1.1 — 2026-12-30

- Fixed: with nothing playing, a tile that Hyprland resized kept its old 3D picture, stretched to the new shape. The scene now redraws for every new size, wakes up for it if it was asleep, and is never stretched on the way.
- Tiles narrower than 270 pixels hide shuffle and repeat (`S` and `R` still work) instead of cutting the buttons off.

## 1.1.0 — 2026-12-29

- **Five demo-scene classics, in 3D.** A dot tunnel, a flight over a landscape, vector balls that turn from sphere to cube, knot, torus, heart and helix, a twister, and a sine scroller that writes the song in balls over copper bars. They morph into the other six scenes; `V` steps through all eleven.
- **The scene hears the room.** When a speaker or phone plays by itself, a microphone can take over from the simulation: the stage then says "room". Omaamp asks before it uses one, opens it only while it is on screen and music plays elsewhere, and never saves or sends sound. Choose the microphone or switch it off under **Look → Scene → Speakers elsewhere**.

## 1.0.0 — 2026-12-29

- **A new look.** Flat tiles over one 3D scene that fills the window, in your Omarchy theme and font, with Hyprland's border, gaps and rounding. It replaces the Winamp look.
- **A real 3D engine.** Bars, prism, wave, orbit, waterfall and scope with lights, reflections and bloom, morphing into each other. The cover hangs in the scene, a new song sends a shockwave through it, and scenes can change by themselves on a beat. Drag to turn it.
- **The list stays.** Three layouts: tiles, full scene and mini. Only the full scene covers the list; the windowshade is gone.
- **One search over everything.** `/` finds songs in your own playlists as you type, says which playlist they are in, and adds Spotify's catalogue when you pause.
- **A library you can see.** Playlists, albums and artists as covers or a list, with sorting, pins, artist pages and a way back.
- **New keys.** One key per action, listed under `?`. Winamp's Z X C V B are gone: `V` is the next scene, `C` the colours.
- Fixed: memory grew for as long as Omaamp ran. Rows, menus and speaker panels were never freed, and covers were kept at full size.
- `omaamp doctor` checks the 3D engine. The package adds pygfx and wgpu (pinned) and needs python-cffi, python-hsluv and python-jinja.

## 0.9.1 — 2026-12-14

- Fold panels and remember Classic, Focus or Mini by tile size. Narrow tiles can show the full equalizer.
- Focus on the cover, play from Next up and scroll through the artist's albums.
- Filter playlists, select several songs to play or queue in order, switch to compact rows and jump to the current track.

## 0.9.0 — 2026-12-14

- Compact Output list with names, pinning, hiding, routes and per-speaker controls.
- Native menus, output and volume in the header, and speaker and volume commands in the bar and terminal.
- Preserve pause across transfers, handle duplicate Connect names, wake speakers on play and optionally lower volume during calls. Amplifier-controlled Hifi pauses during calls.

## 0.8.2 — 2026-12-14

- Optional Soloist local playback, live track and queue updates, startup checks and Spotify desktop fallback.

## 0.8.1 — 2026-12-13

- **Bluetooth in the Output panel.** Find, pair, connect and disconnect Bluetooth speakers without leaving Omaamp, see the battery, and pick the codec (SBC, AAC, LDAC, aptX, whatever the speaker offers). **Reconnect at start** remembers one speaker; **Play here when it connects** moves this computer's music to it when it turns up.
- **A Bluetooth speaker that drops pauses the music** (when this computer was playing to it) and Omaamp says so, instead of the sound jumping to the desk speakers.
- **AirPlay from the speaker cards.** A speaker's AirPlay chip plays this computer's Spotify app to it through PipeWire, with Omaamp's EQ in the chain. It turns AirPlay discovery on if needed and starts playing when the speaker appears. AirPlay runs about 0.3–1.8 s behind.
- A speaker card's Bluetooth chip connects that speaker and plays there.
- `omaamp doctor` lists the AirPlay speakers it can see.
- Bluetooth connect and battery changes now reach Omaamp (0.8.0 missed them).

## 0.8.0 — 2026-12-13

- **Speakers.** Omaamp now knows your speakers, not just Spotify's device list. It finds them on the network (mDNS) and over Bluetooth, and shows each physical speaker once, however many ways it can be reached.
- **KEF speakers, directly.** When the KEF LSX II LT plays, the volume slider and keys set the speaker's own volume (no Web API call, so no quota), and the KEF's changes show at once. Power and source (Wi-Fi, Bluetooth, TV, optical, USB) are in the Output panel.
- **The KEF's own sound settings in the equalizer.** While the KEF plays, the EQ panel shows desk mode, wall mode, treble, bass extension, balance, phase correction and the high-pass filter. These are the speaker's settings, kept in the speaker. Right-click one to restore the speaker's default.
- **Sonos.** The Sonos Port shows what it plays and has play, pause, skip and line-in. Its volume stays with the amplifier it feeds: the slider and keys say "Volume is on your amplifier" and send nothing.
- **Output panel.** The Output button opens a card per speaker: what it is doing, its routes (Spotify Connect, AirPlay, through this computer), **Play here**, and the controls its driver offers. Each card's ⋯ menu sets a **volume limit** (sliders and keys never go past it) and an **EQ preset** that comes back when this computer plays to that speaker.
- Fewer `/me/player` polls while a KEF or Sonos reports its own state: about one every 30 s instead of every 6 s, plus one when the speaker says the track changed.
- `omaamp doctor` checks the speaker libraries, avahi-daemon, and that each KEF and Sonos speaker is reachable.
- The package vendors pykefcontrol 1.0.1 and SoCo 0.33.0 (both MIT, pinned by checksum) in `/usr/lib/omaamp/vendor`, and depends on what they import.

## 0.7.6 — 2026-12-12

- **The player fills its tile.** On a tile between 560 and 980 px wide the player panels used to sit in a fixed 560 px column with blank margins either side. They now stretch: a wider LCD and visualizer, title, signal path, volume, seek bar, transport and EQ graph.
- **The EQ fits the visualizer.** Over Waterfall, Prism, Wave, Orbit and Scope the EQ no longer draws its grid, 0 dB line or flat gain bars across the picture; bands you have moved show as slim marks. Point at the EQ to see everything. Bars and Off look as before.
- The shade strip's buttons no longer overlap the minimize button.

## 0.7.5 — 2026-12-12

- **Now Playing stays current.** It follows every update and refreshes when the window comes back; before, a track that changed while Omaamp was minimized left the panel saying "Nothing playing".
- **Auto headroom.** When the EQ curve, preamp included, would rise above 0 dB, the output comes down by that much, so boosts cannot clip. The amount shows under PRE (for example `A-6`). Turn it off in the menu under Equalizer. With a boosting preset (Rock, Treble Boost, Electronic) music sounds noticeably quieter than in 0.7.4; raise the volume.
- **CLIP light** in the equalizer, estimated from the input's peak level and the EQ curve.
- **The equalizer collapses to one line** while a speaker or phone plays remotely, with **Play here**; the playlist gets the room back.
- **Signal path readout.** The kbps, kHz and MONO/STEREO lights, which were dead with Spotify Connect, are replaced by the stream's real sample rate and the path it takes, for example `Spotify app → EQ → LSX II LT · LDAC`.
- **`omaamp doctor`** lists what Omaamp needs on this machine and what is missing, with the fix.
- The package now depends on `pipewire-zeroconf`, so **Find AirPlay speakers** works out of the box.
- `tools/release.sh` bumps the version, runs the tests, commits and builds the package.

## 0.7.4 — 2026-12-08

- The player no longer re-rasterises its chrome 30 times a second (about a quarter of a CPU core whenever it was on screen).

## 0.7.3 — 2026-12-07

- Stays inside Spotify's Development Mode Web API quota: polling by state, a timed poll at track end, silence after a 429.

## 0.7.2 — 2026-12-05

- Bar widget uses the stock icon slot and an elided label.

## 0.7.1 — 2026-12-05

- The playlist is never squeezed below its minimum; cleaner library rows.

## 0.7.0 — 2026-12-05

- GPU visualizer with six modes and nine colour schemes.

## 0.6.1 — 2026-12-05

- The EQ filter-chain stops on quit; Spotify falls back to the default output.

## 0.6.0 — 2026-12-05

- Real PipeWire equalizer with a live analyzer; responsive compact modes.

## 0.5.0 — 2026-12-05

- Plays through Spotify Connect; pick speakers; playlist covers and metadata.

## 0.4.0 — 2026-12-04

- Omarchy bar widget, minimize to the bar, auto-pause on calls.

## 0.3.1 — 2026-12-04

- Tiles in Hyprland: a resizable window with an adaptive layout.

## 0.3.0 — 2026-12-04

- First release: Winamp-style Spotify player for Omarchy with an embedded cliamp engine.
