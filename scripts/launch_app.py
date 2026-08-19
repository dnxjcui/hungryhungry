"""Thin CLI entry point. Real logic lives in hungryhungry.native_app.main().

This is the primary way to run HungryHungry day to day - it starts both
backend servers and opens the dashboard in a single native window.
"""

from hungryhungry.native_app import main

if __name__ == "__main__":
    main()
