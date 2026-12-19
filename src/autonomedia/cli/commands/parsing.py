"""Shared argparse types for the command modules."""

import argparse

#: The object ``add_subparsers`` returns; each command module adds its own.
type Subparsers = argparse._SubParsersAction[argparse.ArgumentParser]
