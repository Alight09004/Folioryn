

import argparse
import logging
import os
import socket
import time
import uuid

from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import SessionLocal, engine
from app.services.translation_worker import run_once

logger = logging.getLogger("folioryn.worker")


def main() -> None:
    parser = argparse.ArgumentParser(description="Folioryn PostgreSQL translation worker")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.poll_seconds < 0.2:
        parser.error("poll interval must be at least 0.2 seconds")
    if os.getenv("PHASE_C_PRIVATE_ENABLED") != "1":
        raise RuntimeError("Set PHASE_C_PRIVATE_ENABLED=1 for the private development worker")
    with engine.connect() as connection:
        if not inspect(connection).has_table("translation_jobs"):
            raise RuntimeError("Translation job migration is not applied on this database")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4()}"
    logger.info("Translation worker started")
    try:
        while True:
            try:
                job_id = run_once(SessionLocal, owner)
            except (SQLAlchemyError, OSError) as exc:
                logger.error("Worker database operation failed: %s", type(exc).__name__)
                if args.once:
                    raise
                time.sleep(max(args.poll_seconds, 2.0))
                continue
            if job_id:
                logger.info("Processed one step for job %s", job_id)
            if args.once:
                break
            if job_id is None:
                time.sleep(args.poll_seconds)
    except KeyboardInterrupt:
        logger.info("Translation worker stopped")


if __name__ == "__main__":
    main()
