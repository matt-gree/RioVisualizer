"""Character names for the desktop app's menus, from pyrio.

Everything else this module used to hold (character stats, batter and fielder
tables, the hit simulation's tables) is pyrio's now: see ``rio_visualizer.api``.
"""
from pyrio import Character

ID_TO_CHARACTERNAME = {c.id: c.label for c in Character}
ID_TO_CHARACTERNAME[None] = None

CHARACTERNAME_TO_ID = {name: char_id for char_id, name in ID_TO_CHARACTERNAME.items()}
