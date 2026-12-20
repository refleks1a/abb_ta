"""Apply the `app` schema migrations. Run before the server starts: `python -m abb_api.migrate`."""

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from abb_api.config import get_settings

SCRIPT_LOCATION = "abb_api:migrations"


def alembic_config(database_url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", SCRIPT_LOCATION)
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def head_revision() -> str | None:
    config = Config()
    config.set_main_option("script_location", SCRIPT_LOCATION)
    return ScriptDirectory.from_config(config).get_current_head()


def main() -> None:
    command.upgrade(alembic_config(get_settings().database_url), "head")


if __name__ == "__main__":
    main()
