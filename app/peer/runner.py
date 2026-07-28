import asyncio
import io
import logging
import sys

import httpx
import polars as pl

from app.services.strategies import MaskingRegistry

logger = logging.getLogger("frida-peer")


def _anonymize_batch(csv_content: str, method: str, params: dict, columns: list[str]) -> str:
    strategy_cls = MaskingRegistry.get(method)
    strategy = strategy_cls(**params)
    df = pl.read_csv(io.StringIO(csv_content))
    exprs = [strategy.apply_expr(pl.col(col)).alias(col) for col in columns]
    df = df.with_columns(exprs)
    out = io.StringIO()
    df.write_csv(out)
    return out.getvalue()


async def run_peer_loop(base_url: str, token: str, interval: int = 5, version: str = "1.0.0") -> None:
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Peer-Version": version,
    }
    poll_url = f"{base_url.rstrip('/')}/api/v1/peers/batches/next"

    async with httpx.AsyncClient(timeout=30.0) as client:
        while True:
            try:
                resp = await client.get(poll_url, headers=headers)
                if resp.status_code == 204:
                    logger.info("No work available; sleeping")
                elif resp.status_code == 200:
                    payload = resp.json()
                    logger.info(
                        f"Received batch {payload['batch_id']} (seq {payload['sequence_number']}, "
                        f"{len(payload['csv'])} bytes)"
                    )
                    try:
                        result_csv = _anonymize_batch(
                            payload["csv"],
                            payload["config"]["method"],
                            payload["config"]["params"],
                            payload["config"]["columns"],
                        )
                    except Exception as e:
                        logger.error(f"Failed to anonymize batch {payload['batch_id']}: {e}")
                        continue

                    result_url = f"{base_url.rstrip('/')}/api/v1/peers/batches/{payload['batch_id']}/result"
                    result_resp = await client.post(
                        result_url,
                        headers=headers,
                        json={"csv": result_csv},
                    )
                    if result_resp.status_code == 200:
                        logger.info(f"Submitted result for batch {payload['batch_id']}")
                    else:
                        logger.warning(
                            f"Result submission for batch {payload['batch_id']} failed: "
                            f"{result_resp.status_code} {result_resp.text}"
                        )
                elif resp.status_code == 400:
                    logger.error(f"Bad request: {resp.text}")
                    sys.exit(1)
                elif resp.status_code == 401:
                    logger.error("Invalid peer token; exiting")
                    sys.exit(1)
                else:
                    logger.warning(f"Unexpected status {resp.status_code}: {resp.text}")
            except httpx.RequestError as e:
                logger.warning(f"Connection error: {e}")

            await asyncio.sleep(interval)
