"""One-command launcher: generate the synthetic data if missing, then serve the app."""

import uvicorn

from app import config, datagen


def main() -> None:
    """Create data/outage.db when it is missing, then start uvicorn on 0.0.0.0:8000."""
    if not config.DB_PATH.exists():
        datagen.generate()
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
