# Security

Please report a weakness privately: **Security → Report a vulnerability** on
[the repository](https://github.com/chllming/omaamp/security/advisories/new). You should hear back within a week. Only
the newest version gets fixes.

What matters most here:

- **Updates.** Omaamp installs what npm serves under its name only if it is signed with the Ed25519 key whose public half
  is in `omaamp/update.py`. A package that gets past that check, or an older version passed off as new, is serious.
- **The Spotify sign-in.** The token is in `~/.local/state/omaamp/spotify-token.json` (0600) and goes to
  `accounts.spotify.com` and `api.spotify.com` only.
- **The microphone.** Room mode opens it only when you turn it on, measures the sound in memory, and stores nothing.
