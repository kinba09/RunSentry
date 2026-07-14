import uvicorn
from runsentry_config import get_settings

from runsentry_canonicalizer.app import create_app


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.canonicalizer_port,
        log_config=None,
    )


if __name__ == "__main__":
    run()
