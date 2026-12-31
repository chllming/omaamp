These are **synthetic** examples based on Spotify's [Soloist WebSocket API](https://developer.spotify.com/personal/documentation/soloist/reference/websocket-api).
The names, URIs, cover paths, timestamps and device are invented. No playback
session or account was accessed. The tests replay the JSON offline.

To compare with an authorised local session, run `python3 tools/probe_soloist.py --read`.
The probe writes sanitised samples to a new temporary directory by default.
Review any captures for private data before sharing them.
