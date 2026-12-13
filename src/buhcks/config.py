"""Settings: defaults, TOML load/save, and per-run CLI overrides."""

from __future__ import annotations

import json
import tomllib
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

DEFAULT_CONFIG_PATH = Path("~/.config/buhcks/config.toml").expanduser()
PREFERRED_FORMATS = ("compatible epub", "advanced epub")


@dataclass(frozen=True)
class Settings:
    host: str = "100.65.206.55"
    port: int = 2222
    user: str = "root"
    kindle_folder: str = "/mnt/us/books"
    library_dir: str = "~/Books/buhcks"
    preferred_format: str = "compatible epub"
    # Filled in by known_hosts handling at connect time; not user-facing.
    known_hosts: str | None = None

    @property
    def library_path(self) -> Path:
        return Path(self.library_dir).expanduser()


def load(path: Path = DEFAULT_CONFIG_PATH) -> Settings:
    """Read the config file. Missing file or keys fall back to defaults."""
    if not path.exists():
        return Settings()
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    known = {f.name for f in fields(Settings)} - {"known_hosts"}
    values = {k: v for k, v in data.items() if k in known}
    return Settings(**values)


def save(settings: Settings, path: Path = DEFAULT_CONFIG_PATH) -> None:
    """Write the config file as TOML. Only user-facing keys are written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# buhcks configuration", ""]
    for key, value in asdict(settings).items():
        if key == "known_hosts":
            continue
        # JSON string escaping is valid TOML basic-string syntax for these values.
        lines.append(f"{key} = {json.dumps(value) if isinstance(value, str) else value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class Overrides:
    host: str | None = None
    port: int | None = None
    dest: str | None = None  # Kindle destination folder for this run only

    def apply(self, settings: Settings) -> Settings:
        changes: dict[str, object] = {}
        if self.host is not None:
            changes["host"] = self.host
        if self.port is not None:
            changes["port"] = self.port
        if self.dest is not None:
            changes["kindle_folder"] = self.dest
        return replace(settings, **changes) if changes else settings

    @property
    def overridden_keys(self) -> set[str]:
        keys = set()
        if self.host is not None:
            keys.add("host")
        if self.port is not None:
            keys.add("port")
        if self.dest is not None:
            keys.add("kindle_folder")
        return keys
