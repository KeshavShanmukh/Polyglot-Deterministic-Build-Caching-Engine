"""Allows invoking Strata via `python -m strata`."""

from strata.cli.main import main

if __name__ == "__main__":
    raise SystemExit(main())

