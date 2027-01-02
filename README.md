# Omaamp

![Omaamp: now playing, the 3D scene, the equalizer and the queue](docs/omaamp.jpg)

Omaamp is a Spotify player for Omarchy: flat tiles over a 3D scene that plays along with the music. There is a
macOS version too. It has four tiles:

- **now playing**: title, seek line, transport, volume and the speaker in use;
- **the stage**: a window onto the scene, which fills the whole player behind the other tiles;
- **the equalizer**: ten bands on this computer, or the speaker's own settings while a KEF plays;
- **the list**: queue, library, For you and the song page, with one search box over all of it.

It looks like the rest of the desktop: the Omarchy theme's colours and font, and Hyprland's border, gaps and
rounding. A theme switch or `omarchy font set` shows at once. Night and Day are available as fixed looks.

## Install

You need Spotify Premium, and the Spotify app on this computer or a speaker that plays Spotify.

```
npm install -g omaamp && omaamp
```

On **Omarchy** (or Arch, x86_64) it asks before it adds system libraries, puts Omaamp in your own `~/.local/share/omaamp`,
sets up the desktop, offers the Spotify app, and opens Omaamp at [Connect Spotify](#connect-spotify-one-time). On **macOS**
(Apple Silicon, macOS 13 or newer; the equalizer and live scene need 14.2) it puts Omaamp.app in `~/Applications`. No npm?
`mise use -g node`, or take a file from the [releases](https://github.com/chllming/omaamp/releases):
`bash omaamp-VERSION-omarchy.sh`, or the `.dmg`.

**Updates.** Omaamp asks npm once a day whether there is a newer version, fetches it, checks its signature and that it
starts on this computer, and uses it from the next start. A version that fails to open three times is taken back by
itself. Menu → **Updates** has *check now* and the switch to turn it off.

| Command | What it does |
| --- | --- |
| `omaamp update` | Look for a newer version now |
| `omaamp rollback` | Back to the version before |
| `omaamp uninstall` | Take Omaamp out; settings and sign-in stay |
| `npx omaamp --switch` | On Omarchy: from the pacman package to the copy that updates itself |

A copy installed with pacman is never changed by Omaamp; it tells you when there is a newer one.

**On a Mac** these work like on Omarchy: the equalizer (on the Spotify app's sound only), the live and room modes of the
scene, choosing the output, pausing for calls, media keys, and a menu bar item. macOS asks once each for *system audio
recording* (the equalizer and the live scene), the microphone (room mode) and Bluetooth. **These are new in 1.5.0 and have
not been tried with real music yet**; please [say](https://github.com/chllming/omaamp/issues) how it goes. The app is not
signed with an Apple Developer ID yet either: installed through npm it should simply open; the `.dmg` is refused the first
time, until you press **Open Anyway** in System Settings → Privacy & Security. Not there: the bar widget and
the command-line controls. The look follows macOS: Night in dark mode, Day in light mode.

## What an installation contains

Below `~/.local/share/omaamp/app/current` from npm, below `/usr` with pacman:

| Path | What |
| --- | --- |
| `bin/omaamp` | The player, plus `omaamp setup`, `doctor`, `update` |
| `lib/omaamp/omaamp/` | The app (a private Python package) |
| `lib/omaamp/cliamp` | The **embedded engine**: cliamp v2.0.1, built from the pinned tag with a small MPRIS patch |
| `lib/omaamp/vendor/` | Pinned wheels: pykefcontrol and SoCo for the KEF and Sonos drivers; pygfx, wgpu and what they need for the 3D scene |
| `lib/omaamp/omaamp-engine` | The engine wrapper, which keeps the engine apart from any cliamp you run yourself |
| `share/omaamp/` | The engine config, the user services and the Hyprland module, as templates |

The embedded cliamp does the audio work:

- Spotify streaming (go-librespot),
- decoding,
- the EQ,
- the FFT behind the spectrum,
- MPRIS as `org.mpris.MediaPlayer2.omaamp`, so the media keys and the bar's
  media controls show "Omaamp".

The engine keeps everything in **its own home**, `~/.config/omaamp/engine/`:
config, socket, Spotify credentials and playlists. The cliamp TUI that
Omarchy ships (Super+Shift+Alt+M) therefore keeps working alongside Omaamp,
with its own account and socket.

```
 omaamp (GTK4)  ──NDJSON──▶  omaamp-engine.service ─▶ /usr/lib/omaamp/cliamp --daemon ─▶ PipeWire
   │            ~/.config/omaamp/engine/cliamp.sock     (CLIAMP_CONFIG_DIR, MPRIS "omaamp")
   └──HTTPS──▶ Spotify Web API (your Spotify app's client ID; Omaamp's own token)
```

## Setup

The installer runs `omaamp setup`; with pacman run it yourself after every install. It does the per-user part:

- writes `~/.config/hypr/omaamp.lua` and adds `require("hypr.omaamp")` to `hyprland.lua`, after taking a timestamped
  backup. The module tiles the window, turns off Omarchy's translucency for it, and binds **Super+Shift+M** to Omaamp;
- creates `~/.config/omaamp/engine/` (mode 0700), seeded from the template;
- adds the bar widget, and for a copy from npm the launcher, the desktop entry and the user services.

`omaamp setup --remove` undoes it and keeps your data. `omaamp doctor` says what is missing, with the fix.

## Playback: Spotify Connect

Spotify now refuses the audio-decryption keys that open-source clients
(librespot, go-librespot, cliamp, spotifyd) request, for many accounts and
Premium ones too ([librespot #1649](https://github.com/librespot-org/librespot/issues/1649),
[go-librespot #279](https://github.com/devgianlu/go-librespot/issues/279)).
So once Spotify is connected, Omaamp plays through **Spotify Connect**:

- Playback runs on a real Spotify device: this computer's official Spotify
  app (Omaamp starts it hidden, on a special workspace, when you pick it), a
  WiFi speaker, a phone or a TV. Omaamp drives it with the Web API player
  endpoints and follows it by polling `/me/player` (see *Web API budget*).
- **Output** (the speaker button in the now playing tile, or `o`) opens a card per
  speaker (see *Speakers*). Picking an output of this computer (USB,
  Bluetooth, AirPlay) moves only the Spotify app's stream, not the system
  default. The footer has **Find Bluetooth** (a 20 s scan),
  **Find AirPlay** (PipeWire's AirPlay discovery; the package depends on
  `pipewire-zeroconf`) and **Refresh**.
- Library, playlists (with covers and metadata), albums, Liked Songs, search,
  For you and Spotify's own queue all come straight from the Web API.
- Omaamp publishes itself as an MPRIS player
  (`org.mpris.MediaPlayer2.omaamp`), so the bar widget, the media keys and
  the call guard keep working. Minimize and close-while-playing hide the
  window; Omaamp keeps running.
- The equalizer works whenever the sound plays on this computer (see
  below). A WiFi speaker, phone or TV makes its own sound, so the EQ panel
  then collapses to one line with **Play here**, which brings playback back
  to this computer.

## Soloist

Spotify's optional [Soloist player](https://developer.spotify.com/personal/documentation/soloist)
can replace the hidden desktop app for local playback. Install it separately.
For the Arch package review the AUR recipe, fetch the official x86_64 archive over HTTPS,
pin its SHA-256 locally before building, and verify with `makepkg --verifysource`.
Never redistribute the binary. Builds expire 90 days after compilation.

1. With Spotify Premium, generate a [personal key](https://developer.spotify.com/dashboard/soloist).
   Save one line `SOLOIST_API_KEY=…` in `~/.config/omaamp/soloist.env` owned by you with mode 0600.
   The file opts in to automatic startup. Other local accounts may see the key in Soloist's process arguments.
2. Run `omaamp setup`. The user unit starts at login or when you pick This computer.
   The control socket is unauthenticated and bound to 127.0.0.1.
3. Pause first and select your computer's **(Omaamp)** device once in Spotify to pair.
   Run `omaamp doctor` to check pairing and expiry. Sessions live in the private Soloist data directory.

If local startup fails, Omaamp falls back to the desktop app. If an active
Soloist disconnects, Omaamp retries the control connection and waits for Play
before moving playback to the desktop app. Set `local_player` to `desktop`
in preferences to select the desktop app explicitly.

## Speakers

Omaamp merges what it can see of each speaker (Spotify Connect, mDNS on the
network, BlueZ, PipeWire outputs) into one row. KEF and Sonos speakers also
get a direct driver, which talks to the speaker on your network:

- **KEF LSX II LT** (pykefcontrol): its own volume, mute, power and source,
  pushed to Omaamp as they change, and its sound settings in the EQ panel.
  While it plays, the volume slider and keys go to the speaker instead of
  the Web API.
- **Sonos** (SoCo, polled every 2 s while it plays and every 15 s
  otherwise): what it plays, play, pause, skip and line-in. Omaamp leaves the
  volume of a Sonos Port to the amplifier after it, unless its line-out is
  set to Variable *and* `"control_volume": true` is set for it under
  `"speakers"` in `~/.local/state/omaamp/prefs.json`. `"amp_devices"` there names other outputs with an amplifier after
  them.
- Click a row to select an output. Playing music transfers, paused music
  stays paused and an idle selection applies on the next play. Only the
  active row expands. Use **▸** to choose a route, rename, pin or hide a
  speaker, set a volume limit or associate an EQ preset. The active speaker
  stays visible. Names only affect display and lookup.
- **F10** opens the keyboard-accessible menu. Under **Playback → Speaker
  hand-off**, wake on play is enabled by default. Standby on quit and
  standby after 10, 20 or 60 minutes paused are opt-in.
- **Bluetooth** (BlueZ over D-Bus): the panel's Bluetooth section finds,
  pairs (and trusts), connects and disconnects audio devices, shows the
  battery, and switches the A2DP codec (PipeWire card profiles). **Reconnect
  at start** keeps one speaker (`bt_preferred`); **Play here when it
  connects** (`bt_follow`, off by default) moves this computer's music to it.
  If the Bluetooth speaker this computer plays to drops while music plays,
  Omaamp pauses.
- **AirPlay**: a speaker's AirPlay route plays this computer's Spotify app to the
  speaker through PipeWire's AirPlay output (`raop_sink.…`), so Omaamp's EQ
  applies. Omaamp turns discovery on if needed and starts when the output
  appears. Expect 0.3–1.8 s of delay. A speaker marked
  `"airplay_ok": false` under `"speakers"` gets no AirPlay chip.
- While a driver reports the playing speaker's state, Omaamp polls
  `/me/player` five times less often and once more when the speaker says the
  track changed.
- A speaker in standby or off the network shows as such; its volume falls
  back to Spotify Connect, and the driver retries after 2, 5, 15 and 60 s.
- Without the vendored libraries (a checkout without `tools/fetch-vendor.sh`)
  every speaker works through Spotify Connect as before.

## Equalizer

The EQ is real: it is a PipeWire filter-chain, not a picture.

- When Spotify plays on this computer, Omaamp starts a small PipeWire
  process (the transient user unit `omaamp-eq`) with a preamp and 10 biquad
  peaking bands at 70 Hz to 16 kHz. It creates the sink `omaamp_eq_input`
  and moves **only the Spotify app's stream** into it. The EQ plays on to
  the speaker picked under *This computer plays on*. The rest of the desktop
  and the system default output are untouched.
- Gains change live with `pw-cli set-param`: dragging a fader never
  restarts the audio.
- **Auto headroom** (on by default; menu > Equalizer): boosts would push loud
  music past full scale, so when the curve, preamp included, would rise above
  0 dB, the output comes down by that much. Neighbouring boosts add up, so
  this can be more than the largest band (Rock needs about 12 dB). The amount
  stands beside the preset, for example `headroom -6.0 dB`; the bands keep what you set.
- The **clip** light comes on when the input's peak level plus the curve would
  pass full scale. It is an estimate: it assumes the loudest sample sits at
  the curve's highest point.
- A live analyzer reads the monitor of the EQ sink with `pw-record` (never
  a microphone). Each band's column shows the energy in it, behind the line
  that sets its gain. The analyzer runs only while the window is visible and
  music plays locally.
- Presets, flat and on/off glide to their new values instead of jumping.
- While a WiFi speaker, phone or TV plays, the tile is one line that
  says so, with **play here**.
- While a KEF plays, the panel shows **the speaker's own sound settings**
  instead: desk and wall mode with their levels, treble, bass extension,
  balance, phase correction and the high-pass filter. Click on or off;
  drag, click or scroll a stepped setting; right-click restores the
  speaker's default. They live in the speaker, not in Omaamp.
- Controls: drag a band, scroll over it, or right-click to zero it. The
  preamp (`pre`) is the first column.
- Quit (`Ctrl+Q`) pauses the music and stops the `omaamp-eq` unit, and
  Spotify falls back to the default output. Closing or minimizing
  while music plays keeps the EQ in the chain.

## The scene

A real 3D engine (pygfx on wgpu, over Vulkan) draws one scene with lights, reflections, bloom and beams. It has eleven
party modes, five concerts and four chill ones, and they morph into each other instead of cutting:

| Mode | Look |
| --- | --- |
| Bars | A field of bars, one row per moment, with falling caps |
| Prism | A six-fold crystal of bars |
| Dot tunnel | 6,144 shaded balls in a winding tunnel; the spectrum dents its walls and each beat runs a light down it |
| Landscape | A flight through a valley between vector mountains that rise with the music, towers on the slopes |
| Vector balls | 640 balls: sphere, cube, knot, torus, heart, helix, changing on a beat |
| Twister | Three wrung columns; the bass climbs up them |
| Scroller | The song's name in balls on a sine wave, over swinging copper bars |
| Wave | A silk ribbon that follows the waveform |
| Orbit | A ring of spokes around the cover |
| Waterfall | The last seconds of the spectrum as a landscape |
| Scope | The waveform as a glowing tube |
| **House club** | A DJ before a wall of light, lasers in the haze, a mirror ball and 930 dancers in sequins, LED glasses and piping that lights up on the beat |
| **Hard rock** | A wall of amplifiers, a bell, flames and cannons, a band, and 2,700 people in black: long hair, denim, a circle pit and crowd surfers |
| **Stadium** | 3,500 people on the floor in the colours of two sides, with scarves, and 6,144 in the stands, clapping on two and four; a runway, lamp banks and the cover on three screens |
| **Festival** | A sun of light bars at night, flags, confetti and fireworks; tie-dye, straw hats, beach balls and friends on shoulders |
| **Alien planet** | A gate of turning hoops under a ringed planet, saucers for lamps, and 1,640 aliens of four kinds. When the beat returns, the saucers lift a few of them up |
| *Northern lights* | Slow curtains of light over a far town, reflected in the ground |
| *Tide* | A moonlit sea, with the cover as the moon and its light on the water |
| *Halo* | The cover as a planet; 5,200 dots orbit it in rings |
| *Lanterns* | Paper lanterns that take more than a minute to rise out of sight |

The five in bold are the **concerts**; `b` goes there and back. The crowd hears the music. It finds the beat and keeps
counting through gaps, so people jump, punch the air, clap or bang their heads together, and every 32 beats they do
something else. Each venue has its own crowd, with its own clothes, hair and way of dancing. In a quiet passage they sway with their phones up, and when the beat returns everything goes off at
once. The cameras cut on a beat, and some look from the stage into the crowd. Click the stage for the venue's own
fireworks. Lights pulse no faster than the beat, and `-` takes out the lasers, flames and paper.

The last four are the **chill** scenes, made for the corner of your eye. `z` switches between chill and the louder scenes, back to
the one you last used of each. In chill nothing follows the beat: no flashes, beams, sparks or shaking. The music only
shows over seconds, as higher swells or brighter light, and a new song's cover dissolves in place. The meters and the
light around the active tile slow down too, and the scene draws 30 pictures a second at most.


- `v` is the next scene of the same kind and `c` the next colours. `a` lets the scenes change by themselves: party
  scenes on a beat, concerts after a minute, chill scenes every three. `-` and `+` set the bling: beams, sparks, shake and glow, down to none.
- Drag the stage to turn it, click for a shockwave, double-click or `f` for the whole window. There the controls
  leave after three seconds and return when the pointer moves.
- Colours: Theme, Neon, Sunset, Fire, Ice, Aurora, Classic LED, Rainbow and Album art (from the cover). The stage is a
  dark room under every theme, light ones too.
- **live**: when Spotify plays on this computer, the scene follows the real analyzer: an FFT of the EQ sink's monitor.
- **simulated**: a WiFi speaker, phone or TV plays from Spotify's servers, so there is no audio to analyze, and
  Spotify closed its audio-analysis API to new apps (403). Omaamp then animates a music-like simulation at a per-track
  tempo and says so on the stage. **play here** switches to live analysis.
- **room**: a microphone hears the speaker, so the scene follows the real music. Click **use mic?** on the stage, or use
  **Look → Scene → Speakers elsewhere**. The microphone is open only while Omaamp is on screen and music plays on
  another device. Sound is measured in memory and thrown away. It counts as music when the lowest octave moves or a
  beat repeats; hiss, typing and voices alone do not, and very soft music without a beat may not either. Then the stage
  goes back to "simulated". Bluetooth headsets are never used (their microphone would switch the music to telephone
  quality), and a microphone that gives digital silence is skipped.

The scene runs in a process of its own, `omaamp/scene/`. Frames cross over in shared memory, one at a time. If the
graphics driver takes the process down, the music and the window carry on: it is started again, and after three
failures in a minute the flat GTK visualizer takes over the stage until you choose *try again* in the menu. Nothing is
drawn while the window is hidden or the music is paused, and a scene nobody has watched for 30 seconds gives its
memory back. **Look → Scene → Frames** halves the frame rate for laptops. `omaamp doctor` names the GPU in use.

## Signal path

The line at the bottom of the stage shows the path the sound takes (hover it when the tile is narrow), for example:

- `Spotify app → EQ → LSX II LT · LDAC`: this computer plays, through the
  equalizer, to a Bluetooth speaker using the LDAC codec;
- `Spotify Connect → Hifi`: a speaker streams from Spotify itself.

Omaamp cannot know the bitrate a Connect device streams at, so it does not show one.

## Layouts

The tiles fit themselves to whatever size Hyprland gives the window: beside each other when it is wide, stacked when it
is narrow. When there is not enough height the equalizer goes first, then the stage, then the list.

| Key | Layout |
| --- | --- |
| `Alt+1` | Tiles: everything |
| `Alt+2`, `f` | Full scene. `f` or Escape returns to the layout before it |
| `Alt+3`, `m` | Mini: no equalizer and a low stage, so the list gets the room |

The list stays visible in every layout but the full scene.

## Search and library

Press `/` and type. Your own music answers at once: the list you are in, songs in your playlists and Liked Songs (with
the playlists they are in), then playlists, artists and albums. When you pause typing, Spotify's catalogue follows
below, without repeating what is already yours. The arrows move, Enter plays or opens, Escape goes back to where you
were.

Tabs above the results pick a kind: **all**, **songs**, **albums**, **artists** or **playlists**, with how many there are
of each. *All* shows the best few of every kind; a tab shows everything that was found of its own. Click one, or press Tab
and Shift+Tab while you type. Switching asks Spotify nothing new, and going back from a result returns to its tab.

**library** shows playlists, albums and artists as covers or as a list (`g`), by recent use, name or size. Pin what you
use most from its page or the right-click menu. Playlists, albums and artists open as pages; Backspace goes back.

Your own songs are searchable because Omaamp keeps an index in `~/.cache/omaamp/library.json` (0600). The first
sync takes several minutes, slowly on purpose (see *Web API budget*), while everything else works. After that only
playlists that changed are read again. Spotify does not list the songs of playlists you follow but do not own; those
are found by name and can still be played. Disconnecting Spotify deletes the index.

Hold Ctrl or Shift to select several songs and right-click to play or queue them in list order. **View → Compact
rows** fits more on screen, and `l` glides to the playing song. Scrolling by hand suspends that for ten seconds.

## From the command line

With Omaamp running in Connect mode, use `omaamp speaker` to list outputs.
The active row has a star. `omaamp speaker NAME` accepts a displayed name,
original name, unique prefix or ID. Ambiguous names list the matches.
`omaamp vol` reads the level, `omaamp vol 35` sets it and `omaamp vol +5`
or `omaamp vol -5` adjusts it. Speaker limits and amplifier ownership apply.
Transport commands are `play`, `pause`, `toggle`, `next` and `prev`.
They use the running player's session bus without opening a new window.

## In the Omarchy bar

`omaamp setup` adds the **Omaamp** widget to the bar, after Network. It
follows the engine over MPRIS, so it keeps working while the window is
minimized or closed:

- click the note to play or pause;
- click the title to bring Omaamp back;
- middle-click for the next track, scroll for previous or next;
- Ctrl+scroll to adjust volume by five points per step
- right-click for artwork, controls, a speaker picker, volume and call status.

**Minimize to the bar** in the menu closes the window and keeps the music playing.

## Calls

`omaamp-callguard.service` runs alongside the engine and treats a call as
another app capturing from a real microphone. That covers browsers (Meet,
Teams, Slack, Zoom web), Discord and native call apps.

- When a call starts while Omaamp is playing, Omaamp pauses after 1.5 s.
- When the call ends, it resumes after 4 s, but only if the guard was what
  paused it.

Monitor sources, Voxtype dictation and screen recorders don't count. Toggle it
in **Playback → Calls**. You can also lower the volume to 30% of its
previous level or do nothing. Omaamp restores the original level only if
you stayed on the same output and left the volume alone. With amplifier
volume control, playback pauses instead. **Resume after calls** controls
automatic playback resumption. `omaamp callguard --check` shows
what currently counts as a call.

## Connect Spotify (one time)

Spotify throttles the shared client ID that open-source players use (it once
sent a 24-hour `Retry-After`), so Omaamp uses a free app of your own. The
first run opens **connect spotify**, and has everything to copy:

1. The **Spotify app** plays the music on this computer. Open it once and sign in.
2. **Make your key**: an app at Spotify's developer page named Omaamp, with the redirect
   `http://127.0.0.1:19873/callback` and **Web API** ticked.
3. Paste its **Client ID**, press **connect**, and press **Agree** in the browser.

On a second computer, skip 2 and use the same Client ID. Both then share one Web API budget (below).

Omaamp may read your library and what plays, and control playback. It cannot change your playlists.

With `"backend": "engine"` in `prefs.json` the embedded engine plays instead, and needs its own sign-in: also add
`http://127.0.0.1:19872/login` as a redirect. Its TUI then runs hidden in a pseudo-terminal, Omaamp catches its
sign-in URL through a stand-in `xdg-open`, and the same browser tab carries on through it.

Omaamp's Web API token is in `~/.local/state/omaamp/spotify-token.json` (0600)
(on a Mac in `~/Library/Application Support/omaamp`). You need Spotify Premium.

### Web API budget

Spotify answers `429 QUOTA_EXCEEDED` once a Development Mode developer account
has used up its Web API budget. The budget is unpublished, is shared by every
Development Mode app on that developer account, and is not raised by Premium:
Premium is what Connect playback and owning a Development Mode app require.
Extended Quota Mode, which lifts it, is only granted to organisations.

So Omaamp polls by state, interpolates the position locally, and times one poll for the end of the current track:

| | window on screen | minimized or on a hidden workspace |
| --- | --- | --- |
| playing | every 6 s | every 30 s |
| paused or nothing playing | every 20 s | every 90 s |

A command is followed by two polls (0.6 s and 2 s later), and focusing or
restoring the window refreshes at once. Whether the tile is on a shown
workspace comes from Hyprland's IPC socket. After a 429, Omaamp makes no
calls until Retry-After has passed (at most an hour) and shows
"Quota used up · back HH:MM". A quota 429 also doubles every interval, up to
4x, until an hour after the block ends.

Omaamp counts its calls. `~/.local/state/omaamp/api-usage.json` holds the last
hour by endpoint, rewritten at most once a minute and on every 429.

## Using it

`omaamp doctor` checks the package, the Spotify sign-in and quota, the
Spotify app, AirPlay discovery, Bluetooth, the speaker libraries,
avahi-daemon, that each KEF and Sonos speaker is reachable, the call guard,
the Hyprland rule and the bar widget, and prints the fix for anything
missing. It changes nothing.

One key, one action, whenever no text field has the focus. `?` shows them all in the player.

| Key | Action |
| --- | --- |
| `Space`, `n`, `p` | Play or pause, next, previous |
| `←` `→`, `[` `]` | Seek 5 seconds, volume (the wheel works too) |
| `/`, `Ctrl+F` | Search everything |
| `Tab`, `Shift+Tab` | While searching: all, songs, albums, artists, playlists |
| `j` `k` or arrows, `Enter`, `q` | Move in the list, play or open, add to the queue |
| `1` `2` `3` `4` | Queue, library, For you, song |
| `v`, `c`, `a`, `-` `+` | Next scene, colours, change scenes by itself, bling |
| `z`, `b` | Chill scenes, concerts, and back |
| `f`, `m`, `e`, `o` | Full scene, mini, equalizer, speakers |
| `s`, `r`, `g`, `l` | Shuffle, repeat, covers or list, show the playing song |
| `F10`, `Ctrl+Q` | Menu, quit and stop the music |

**For you** collects:

- more by the current artist,
- picks in the artist's genres,
- your top tracks from the last four weeks,
- recently played.

It is built from these sources because Spotify no longer offers
recommendations, related artists or an artist's top tracks to new apps.

**Playing lists:** double-clicking a track plays its list starting there.
Albums and suggestion lists load through the engine's local playlist named
"Omaamp", which lives in the engine's own home.

**Menu:** right-click, F10 or the menu button. It holds the theme (Omarchy, Night or Day), the text size, the
scene, playback, speakers, the Spotify account and the engine controls.

**Closing:** if music is playing when you close the window, playback continues
and Super+Shift+M brings the window back. If nothing is playing, closing also
stops the engine service.

## Development

```bash
tools/fetch-vendor.sh                                 # pinned speaker libraries and 3D engine into ./vendor
bin/omaamp --demo                                     # fake playback
tools/test.sh                                         # every test, offline, eight files at a time
gtk4-broadwayd :17 &                                  # offscreen rendering, desktop untouched
GDK_BACKEND=broadway BROADWAY_DISPLAY=:17 bin/omaamp --demo --snapshot /tmp/omaamp.png
OMAAMP_TEST_SIZE=787x768 OMAAMP_VIZ=orbit:album OMAAMP_DEMO_TAB=library …  # size, scene and colours, tab
OMAAMP_DEMO_LAYOUT=full OMAAMP_DEMO_FIND=night …       # layout, search
tools/probe_speakers.py --read                        # read-only LAN probe; records the test fixtures
tools/build-package.sh                                # the pacman package, from the last commit, into dist/
tools/build-mac.sh [--on USER@MAC]                    # Omaamp.app, on a Mac or over ssh
tools/build-npm.sh [linux] [mac]                      # the npm packages, signed with the release key
```

`bin/omaamp setup` installs user-level stand-ins that point at the checkout; its engine is the system cliamp.

The command-line flags:

- `--demo` shows fake playback and never contacts cliamp or Spotify.
- `--snapshot FILE` renders the window to a PNG and exits.
- `--connect` opens Connect Spotify.
- `--no-engine` never starts the engine.

**Code map**

| File | Role |
| --- | --- |
| `paths.py` | Installed versus checkout layout |
| `engine.py` | IPC client and engine lifecycle |
| `spotify.py` | Web API, PKCE token, engine config |
| `signin.py` | One-tab sign-in, hidden TUI |
| `setup.py` | `omaamp setup` |
| `app.py` | Playback, speakers, settings, actions, keys |
| `window.py` | The window and the one loop that drives everything that moves |
| `tiles.py` | Where the tiles go, and drawing them over the scene |
| `deck.py` | Now playing, stage, equalizer and key tiles |
| `playlist.py` | The list tile: search, pages, library, queue, For you, setup |
| `song.py` | The song page |
| `library.py` | The index of your own library, its sync and its search |
| `scene/` | The 3D scene: `client.py` in the player, `worker.py` and `world.py` in its own process |
| `viz.py` | What the scene listens to, colour schemes, and the flat fallback |
| `look.py`, `theme.py`, `palettes.py` | Hyprland's metrics, theme colours, font, CSS |
| `images.py` | Covers: loading, and memory and disk limits |
| `menus.py`, `menu_items.py` | Native menus |
| `signalpath.py` | The signal path readout |
| `doctor.py` | `omaamp doctor` |
| `backends/connect.py` | Spotify Connect playback over the Web API |
| `devices/` | Speaker discovery (Avahi, BlueZ), the merge into one record per speaker, the KEF and Sonos drivers, vendored-library loading |
| `speakers.py` | SpeakerHub: the speaker list and a driver per KEF/Sonos speaker |
| `outputpanel.py` | The Output list and speaker details |
| `pweq.py`, `analyzer.py`, `outputs.py`, `bluetooth.py` | Sound on Omarchy: the equalizer, the analyzer, outputs |
| `macaudio.py`, `macdesk.py` | The same on a Mac (with `packaging/mac/audio.m`), media keys and the menu bar item |
| `update.py`, `ed25519.py` | Updates from npm: fetch, check, try, take back |
| `npm/omaamp/` | The launcher on npm |
| `packaging/` | PKGBUILD, the Omarchy installer, the Mac app, pinned libraries |

## Licence

MIT, see `LICENSE`. The packages also contain the work of others: the embedded engine is a separate program under the
GPL-3.0, and the Mac app has GTK and friends under the LGPL. `THIRD-PARTY.md` lists them all, with where their source is.

Omaamp is not made, endorsed or supported by Spotify.
