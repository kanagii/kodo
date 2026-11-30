# apps/profile/themes.py
"""Every theme Kodo offers, in menu order.

General themes color the whole app; codebox themes color only the code
editor. Each general theme names the codebox theme it pairs with, which
the editor uses while the user's codebox choice is "matching".

Adding a theme:
  general  -> one entry in GENERAL_THEMES + a [data-theme="key"] block in
              static/css/shared/base.css
  codebox  -> one entry in CODE_THEMES + a [data-code-theme="key"] block in
              static/css/shared/codebox-themes.css
Keys are stored on Profile, so they must fit max_length=20 and should
never be renamed once in use.
"""

DEFAULT_GENERAL_THEME = "kodo-dark"
DEFAULT_CODE_THEME = "kodo"

# (key, label, group, paired codebox theme)
GENERAL_THEMES = [
    ("kodo-dark", "Kodo Classic Dark", "Dark", "kodo"),
    ("mocha", "Catppuccin Mocha", "Dark", "mocha"),
    ("macchiato", "Catppuccin Macchiato", "Dark", "macchiato"),
    ("frappe", "Catppuccin Frappé", "Dark", "frappe"),
    ("dracula", "Dracula", "Dark", "dracula"),
    ("tokyo-night", "Tokyo Night", "Dark", "tokyo-night"),
    ("ayu-mirage", "Ayu Mirage", "Dark", "ayu-mirage"),
    ("one-dark", "One Dark Pro", "Dark", "one-dark"),
    ("nord", "Nord", "Dark", "nord"),
    ("kodo-light", "Kodo Classic Light", "Light", "kodo-light"),
    ("latte", "Catppuccin Latte", "Light", "latte"),
    ("sakura", "Sakura", "Light", "sakura"),
    ("ayu-light", "Ayu Light", "Light", "ayu-light"),
    ("github-light", "GitHub Light", "Light", "github-light"),
]

# (key, label, group)
CODE_THEMES = [
    ("kodo", "Kodo Classic", "Kodo"),
    ("kodo-light", "Kodo Classic Light", "Kodo"),
    ("mocha", "Catppuccin Mocha", "Catppuccin"),
    ("macchiato", "Catppuccin Macchiato", "Catppuccin"),
    ("frappe", "Catppuccin Frappé", "Catppuccin"),
    ("latte", "Catppuccin Latte", "Catppuccin"),
    ("sakura", "Sakura", "Popular"),
    ("dracula", "Dracula", "Popular"),
    ("monokai", "Monokai", "Popular"),
    ("one-dark", "One Dark Pro", "Popular"),
    ("night-owl", "Night Owl", "Popular"),
    ("shades-purple", "Shades of Purple", "Popular"),
    ("noctis", "Noctis", "Popular"),
    ("moonlight", "Moonlight", "Popular"),
    ("panda", "Panda", "Popular"),
    ("city-lights", "City Lights", "Popular"),
    ("nord", "Nord", "Popular"),
    ("tokyo-night", "Tokyo Night", "Tokyo Night"),
    ("tokyo-storm", "Tokyo Night Storm", "Tokyo Night"),
    ("tokyo-day", "Tokyo Night Day", "Tokyo Night"),
    ("ayu-dark", "Ayu Dark", "Ayu"),
    ("ayu-mirage", "Ayu Mirage", "Ayu"),
    ("ayu-light", "Ayu Light", "Ayu"),
    ("github-dark", "GitHub Dark", "GitHub"),
    ("github-light", "GitHub Light", "GitHub"),
]

GENERAL_THEME_CHOICES = [(key, label) for key, label, _group, _pair in GENERAL_THEMES]
CODE_THEME_CHOICES = [(key, label) for key, label, _group in CODE_THEMES]

GENERAL_KEYS = {key for key, *_ in GENERAL_THEMES}
CODE_KEYS = {key for key, *_ in CODE_THEMES}
CODE_LABELS = dict(CODE_THEME_CHOICES)
PAIRS = {key: pair for key, _label, _group, pair in GENERAL_THEMES}


def paired_code_theme(general_key):
    """The codebox theme that matches a general theme."""
    return PAIRS.get(general_key, DEFAULT_CODE_THEME)


def resolve_code_theme(general_key, code_key):
    """The codebox theme to show. An empty or unknown code_key means
    "matching", so the editor follows the general theme."""
    if code_key in CODE_KEYS:
        return code_key
    return paired_code_theme(general_key)


def _grouped(items, group_index):
    groups = []
    for item in items:
        group = item[group_index]
        if not groups or groups[-1]["name"] != group:
            groups.append({"name": group, "themes": []})
        groups[-1]["themes"].append({"key": item[0], "label": item[1]})
    return groups


def general_theme_groups():
    """GENERAL_THEMES as [{"name": "Dark", "themes": [{key, label, pair}]}]."""
    groups = _grouped(GENERAL_THEMES, 2)
    for group in groups:
        for theme in group["themes"]:
            theme["pair"] = PAIRS[theme["key"]]
    return groups


def code_theme_groups():
    """CODE_THEMES as [{"name": "Catppuccin", "themes": [{key, label}]}]."""
    return _grouped(CODE_THEMES, 2)
