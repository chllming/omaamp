# Omaamp

![Omaamp: now playing, the 3D scene, the equalizer and the queue](https://raw.githubusercontent.com/chllming/omaamp/main/docs/omaamp.jpg)

A Spotify player with a live 3D scene, for [Omarchy](https://omarchy.org) and macOS (Apple Silicon).

```
npm install -g omaamp
omaamp
```

The first `omaamp` downloads the app for your computer, checks its signature, installs it and opens the Spotify setup:
three steps, about two minutes, once. After that `omaamp` opens the player, and it keeps itself up to date: a new version
is fetched in the background and used the next time you open it.

| | |
|---|---|
| `omaamp` | install it, or open it |
| `omaamp update` | look for a new version now |
| `omaamp rollback` | go back to the version before |
| `omaamp doctor` | what works here, and what is missing |
| `omaamp uninstall` | take it out again (then `npm uninstall -g omaamp`) |

You need Spotify Premium. On Omarchy, pacman asks for your password once, for GTK and the other system libraries.
This package runs no install scripts.

On a Mac, the equalizer, live scene and other sound features are new in 1.5.0 and have not been tried with real music yet.

Source, documentation and issues: https://github.com/chllming/omaamp. MIT licence; the bundled playback engine for
Omarchy is GPL-3.0. Not affiliated with or endorsed by Spotify.
