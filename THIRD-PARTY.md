# What Omaamp ships that others made

Omaamp's own code, everything in this repository unless it says otherwise, is under the MIT licence (`LICENSE`). The
packages also contain the work of others, under their own licences.

## In the Omarchy packages (pacman and npm)

| What | Licence | Where its licence is |
| --- | --- | --- |
| [cliamp](https://github.com/bjarneo/cliamp) 2.0.1, with `packaging/arch/cliamp-mpris-env.patch` | MIT | `share/licenses/omaamp/cliamp-LICENSE` |
| [go-librespot](https://github.com/devgianlu/go-librespot) 0.9.0, linked into the same program | **GPL-3.0** | `share/licenses/omaamp/go-librespot-LICENSE` |
| pykefcontrol, SoCo, pylinalg | MIT | `share/licenses/omaamp/` |
| pygfx, wgpu, rendercanvas, freetype-py | BSD | `share/licenses/omaamp/` |
| uharfbuzz | Apache-2.0 | `share/licenses/omaamp/` |

The program `lib/omaamp/cliamp` therefore is, as a whole, under the **GPL-3.0**. It is a program of its own: Omaamp starts
it and talks to it over a socket. Its complete source, with the patch and every Go module it is built from, is
`omaamp-engine-source-VERSION.tar.xz` on the [release page](https://github.com/chllming/omaamp/releases) of the same
version; `packaging/arch/PKGBUILD` has the commands that build it.

## In Omaamp.app

The libraries above except cliamp and go-librespot, [rubicon-objc](https://github.com/beeware/rubicon-objc) (BSD), and:

- Python, GTK 4, GLib, Pango, Cairo, NumPy and what they need, from conda-forge. GTK, GLib, Pango, Cairo and some of the
  others are under the **LGPL**: they are separate dynamic libraries in `Contents/Resources/runtime/lib`, which you may
  replace with your own (sign the app again afterwards: `codesign --force --deep --sign - Omaamp.app`).
  `Contents/Resources/licenses/runtime.tsv` names each one with its version, licence and origin, and the folders beside
  it hold the licence texts. `packaging/mac/runtime.lock` pins them.
- JetBrains Mono with Nerd Fonts' icons, SIL Open Font License 1.1 (`packaging/mac/fonts/OFL-JetBrainsMono.txt`).

## Spotify

Omaamp is not made, endorsed or supported by Spotify. Spotify is a trademark of Spotify AB. Omaamp contains no Spotify
software; it plays through the Spotify app you install and the Web API key you make yourself, under Spotify's terms.
