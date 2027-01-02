"""The 3D stage: a pygfx scene in its own process, seen through shared memory.

``client`` runs in the player and never imports the 3D libraries; ``worker`` is the scene process.
"""

MODES = ("bars", "orbit", "waterfall", "wave", "scope", "prism",
         "tunnel", "landscape", "balls", "twister", "scroller",
         "lights", "tide", "halo", "lanterns",
         "club", "rock", "stadium", "festival", "alien")
