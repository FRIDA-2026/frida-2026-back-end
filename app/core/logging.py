import logging


def configure_pipeline_timing_logging() -> None:
    logger = logging.getLogger("app.pipeline_timing")
    if logger.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.propagate = False
    logger.setLevel(logging.INFO)
