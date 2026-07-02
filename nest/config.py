"""Static configuration and filesystem paths.

Editable, user-facing settings (budget, income, commute anchor, ...) live in the
``settings`` table instead — see ``seed.DEFAULT_SETTINGS`` — so Alyssa can change
them in the app. This module only holds things that are fixed for a given install.
"""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "Nest"

# The package dir is nest/, the project root is its parent.
PACKAGE_DIR = Path(__file__).resolve().parent
BASE_DIR = PACKAGE_DIR.parent

# All local, all private. This directory is the single home for Alyssa's data.
# The env overrides exist mainly so tests and demos can use a throwaway database.
DATA_DIR = Path(os.environ["NEST_DATA_DIR"]) if os.environ.get("NEST_DATA_DIR") else BASE_DIR / "data"
DB_PATH = Path(os.environ["NEST_DB_PATH"]) if os.environ.get("NEST_DB_PATH") else DATA_DIR / "nest.db"

TEMPLATES_DIR = PACKAGE_DIR / "web" / "templates"
STATIC_DIR = PACKAGE_DIR / "web" / "static"

# Which scoring engine is active. Swapping this (or registering a new one) is the
# main seam for future Open/Pick evolution of scoring strategies.
DEFAULT_ENGINE = "weighted_rule_v0"
