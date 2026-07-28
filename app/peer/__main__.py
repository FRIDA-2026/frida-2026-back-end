import argparse
import asyncio
import logging

from app.peer.runner import run_peer_loop


def main() -> None:
    parser = argparse.ArgumentParser(description="FRIDA peer polling agent")
    parser.add_argument("--base-url", required=True, help="Hub API base URL, e.g. http://localhost:8000")
    parser.add_argument("--token", required=True, help="Peer API token")
    parser.add_argument("--interval", type=int, default=5, help="Seconds between polls")
    parser.add_argument("--version", default="1.0.0", help="Peer software version")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_peer_loop(args.base_url, args.token, args.interval, args.version))


if __name__ == "__main__":
    main()
