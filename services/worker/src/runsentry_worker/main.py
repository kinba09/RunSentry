import asyncio

from runsentry_config import get_settings

from runsentry_worker.worker import Worker, configure_logging


def run() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    asyncio.run(Worker(settings).run())


if __name__ == "__main__":
    run()
