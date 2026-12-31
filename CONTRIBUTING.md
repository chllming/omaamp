# Contributing

Problems and ideas are welcome as [issues](https://github.com/chllming/omaamp/issues); small pull requests too. For
something large, open an issue first, so nobody works for nothing.

**Run it from a checkout** (Omarchy, with the packages from `depends` in `packaging/arch/PKGBUILD`):

```bash
tools/fetch-vendor.sh      # the pinned speaker libraries and 3D engine, into ./vendor
bin/omaamp --demo          # fake playback, never contacts Spotify
tools/test.sh              # every test, offline, a few seconds
```

**What a change needs**

- `tools/test.sh` passes, and something that was broken gets a test that fails without the fix.
- Under "Unreleased" in `CHANGELOG.md`, one line for a user, not about the code.
- No new dependency without a reason: the Omarchy package uses what Omarchy has.
- Nothing personal in tests and recordings. `tools/probe_speakers.py` removes most of it; look again before you commit.

**What fits.** Omaamp is a music player that looks at home on Omarchy, on one screen, at a glance. It never sends
anything anywhere but to Spotify, your speakers and (once a day, for updates) npm. It does not download, record or share
music, and it is not a way around Spotify Premium: changes for that are not taken.

Style: lines up to 120 characters, comments only for what the code cannot say.

You keep your copyright; by sending a change you put it under the MIT licence.
