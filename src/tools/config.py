"""Read the YAML configs."""

import yaml


def load_config(path):
    """Read a YAML file into a dict."""
    return yaml.safe_load(path.read_text(encoding="utf-8"))
