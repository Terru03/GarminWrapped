"""Compatibility shim: the report script is now garmin_wrapped.py.

Old shortcuts that run this file keep working; it simply runs the new module.
"""
import sys

import garmin_wrapped

if __name__ == "__main__":
    sys.exit(garmin_wrapped.cli())
