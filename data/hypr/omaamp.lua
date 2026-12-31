-- Omaamp: Spotify player for Omarchy.
-- Written to ~/.config/hypr/omaamp.lua by `omaamp setup`; undo with
-- `omaamp setup --remove`.

-- Omaamp tiles like any other app and lays itself out for the tile it gets
-- (two columns when wide, stacked when narrow). It opts out of Omarchy's
-- default window translucency: artwork and small text must not show the
-- windows behind them.
o.window([[^christianlanng\.Omaamp$]], {
  tag = "-default-opacity",
  opacity = "1 1",
  tile = true,
})

-- Super+Shift+M opened the Spotify client; open (or focus) Omaamp instead.
-- The Spotify client stays available from the app launcher.
hl.unbind("SUPER + SHIFT + M")
o.bind("SUPER + SHIFT + M", "Music (Omaamp)", { launch = "@OMAAMP_BIN@", focus = "christianlanng.Omaamp" })
