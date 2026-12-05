"""Run separately from FastAPI: python -m app.ingestion_worker."""

import argparse
import logging
import os
import socket
import time
import uuid

from sqlalchemy import inspect

from app.core.database import SessionLocal, engine
from app.services.ingestion_jobs import run_once

logger = logging.getLogger("folioryn.ingestion")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.poll_seconds < 0.2:
        parser.error("Poll interval must be at least 0.2 seconds")
    if os.getenv("PHASE_D1_PRIVATE_ENABLED") != "1":
        raise RuntimeError("Private ingestion flag must be enabled")
    with engine.connect() as connection:
        if not inspect(connection).has_table("ingestion_jobs"):
            raise RuntimeError("Universal ingestion migration is not applied")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4()}"
    while True:
        result = None
        try:
            result = run_once(SessionLocal, owner)
            if result:
                logger.info("Processed ingestion step for job %s", result)
        except Exception as exc:
            logger.error("Ingestion worker operation failed: %s", type(exc).__name__)
            if args.once:
                raise
            time.sleep(max(2, args.poll_seconds))
        if args.once:
            return
        if not result:
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
