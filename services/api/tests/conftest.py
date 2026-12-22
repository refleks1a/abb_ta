"""Tests state every setting they need; a developer's own `.env` must not change them."""

from abb_api.config import Settings

Settings.model_config["env_file"] = None
