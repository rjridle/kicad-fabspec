"""__init__.py -- the fabspec package: write, plot, export and package a KiCad PWB fabrication drawing

The package behind the KiCad plugin and the command-line shims.  Library code
never prints: it reports through a `report(str)` callback and raises
FabError(message) for anything the user should see as is.

Usage:
  import fabspec
  fabspec.__version__          the plugin's version (build-pcm.py checks it against metadata.json)
  raise fabspec.FabError(msg)  the user-facing error every module raises

Outputs:
  None (reads only). Defines __version__ and FabError; prints nothing on import.

Library: imported by ui.py, every module of this package and the command-line shims
bin/fab-package, bin/fab-drawing-plot and bin/fab-drawing-edit.py
"""

__version__ = "0.4.0"


class FabError(Exception):
    """A user-facing error: the message is shown to the user as written."""
