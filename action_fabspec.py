"""action_fabspec.py -- KiCad plugin entry point for the "fabspec" action (see plugin.json)

KiCad runs this file in the plugin's virtual environment when the user picks the
FabSpec button; it only hands over to ui.run_action("fabspec"), which opens the one
FabSpec window.

Usage:
  (started by KiCad, not by hand)

Outputs:
  See ui.py; errors go to a message box and fabrication/fabtools.log.

Library: started by KiCad's API plugin loader (plugin.json), not run by hand
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ui  # noqa: E402

ui.run_action("fabspec")
