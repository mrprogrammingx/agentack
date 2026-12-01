"""The words of readable random site names, adjective-noun-NNNN ("calm-river-4821").

Neutral words only: nature, colours and plain good qualities. Every adjective-noun pair
passes the name filter (tests/test_names.py checks all of them), and the words are short
enough that the longest name stays well under the 30-character limit.
"""

from __future__ import annotations

ADJECTIVES = (
    "agile", "alert", "amber", "ample", "azure", "bold", "bouncy", "brave", "breezy", "bright",
    "brisk", "calm", "candid", "cheery", "civic", "clear", "coral", "cosmic", "cozy",
    "crimson", "crisp", "curious", "daring", "dapper", "deft", "dewy", "dreamy", "eager", "early",
    "earnest", "easy", "elated", "epic", "fabled", "fair", "fancy", "fearless", "festive", "fleet",
    "floral", "fluent", "fond", "frank", "fresh", "friendly", "frosty", "gentle", "giddy", "gilded",
    "glad", "glossy", "graceful", "grand", "green", "happy", "hardy", "hazel", "hearty", "honest",
    "hopeful", "humble", "icy", "ideal", "jade", "jolly", "jovial", "joyful", "keen", "kind",
    "lavish", "leafy", "lilac", "lively", "loyal", "lucid", "lucky", "lunar", "magic", "mellow",
    "merry", "mighty", "minty", "misty", "modest", "nautical", "neat", "nimble", "noble", "novel",
    "oaken", "olive", "pearly", "peppy", "placid", "plucky", "polite", "prime", "proud",
    "quick", "quiet", "radiant", "rapid", "regal", "royal", "rugged", "rustic", "sandy", "scarlet",
    "sharp", "shiny", "silky", "simple", "sleek", "smart", "smooth", "snowy",
    "solar", "solid", "sonic", "sparkly", "spirited", "spry", "stable", "starry", "steady", "stellar",
    "sturdy", "sublime", "sunlit", "sunny", "swift", "teal", "tender", "thrifty", "tidy", "timely",
    "tranquil", "true", "upbeat", "urban", "valiant", "velvet", "verdant", "vital", "vivid", "warm",
    "wavy", "windy", "wise", "witty", "woven", "young", "zesty", "zippy",
)

NOUNS = (
    "acorn", "anchor", "aspen", "atlas", "aurora", "badger", "bamboo", "banjo", "beacon", "beetle",
    "birch", "bison", "blossom", "bramble", "breeze", "brook", "canyon", "cedar", "cello", "cherry",
    "cliff", "cloud", "comet", "compass", "cove", "crane", "creek", "crest", "cricket", "crystal",
    "cypress", "daisy", "dawn", "delta", "dolphin", "dune", "dusk", "eagle", "echo", "ember",
    "falcon", "feather", "fern", "field", "finch", "fjord", "flame", "forest", "fox", "galaxy",
    "garden", "geyser", "glacier", "glade", "glow", "grove", "gull", "harbor", "harp", "haven",
    "hawk", "heath", "heron", "hill", "horizon", "island", "ivy", "jasmine", "kettle", "kite",
    "koala", "lagoon", "lake", "lantern", "larch", "lark", "leaf", "lemur", "lichen", "lily",
    "linden", "lotus", "lynx", "mango", "maple", "marble", "meadow", "melody", "mesa", "meteor",
    "moon", "moss", "mountain", "nebula", "nectar", "nova", "oak", "oasis", "ocean", "opal",
    "orbit", "orchid", "otter", "owl", "panda", "pearl", "pebble", "pelican", "penguin", "petal",
    "pine", "planet", "plum", "pond", "poppy", "prairie", "prism", "puffin", "quartz", "quill",
    "rain", "raven", "reef", "ridge", "ripple", "river", "robin", "rocket", "sable", "sage",
    "sail", "salmon", "sapphire", "sequoia", "shore", "sky", "spark", "sparrow", "spruce", "star",
    "stone", "stream", "summit", "sun", "swan", "thistle", "thunder", "tide", "tiger", "timber",
    "trail", "tulip", "tundra", "valley", "voyage", "walrus", "wave", "whale", "willow", "wind",
    "wren", "zebra", "zenith",
)
