"""Gets the HTTPS certificate through Cloudflare DNS, and renews it when it is due.

setup-windows.ps1 runs this once, and then a scheduled task runs it every hour:
    python certificate.py <lego program> <caddy program>
"""
import logging
import os
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from serve import HERE, load_settings


def run(command, **options):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **options)
    if result.stdout.strip():
        logging.info("%s", result.stdout.strip())
    return result.returncode


def main():
    lego, caddy = sys.argv[1:3]
    load_settings(HERE / "settings.env")
    data = Path(os.environ["DATA_DIR"])
    domain = os.environ["DOMAIN"]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            RotatingFileHandler(data / "certificate.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )
    certificate = data / "certificate" / "certificates" / f"{domain}.crt"
    before = certificate.read_bytes() if certificate.exists() else None
    # Wait a fixed time for the DNS record instead of looking it up, because some office networks block outside DNS servers.
    failed = run(
        [lego, "run", "--accept-tos", "--dns", "cloudflare", "--dns.propagation.wait", "30s", "--no-random-sleep",
         "--domains", domain, "--path", str(data / "certificate"), "--log.format", "text"],
        env={**os.environ, "CLOUDFLARE_DNS_API_TOKEN": os.environ["CLOUDFLARE_API_TOKEN"]},
    )
    after = certificate.read_bytes() if certificate.exists() else None
    if after != before and before is not None:
        # The file names stay the same, so Caddy has to be told to read them again.
        run([caddy, "reload", "--force", "--adapter", "caddyfile", "--config", str(data / "Caddyfile")])
    if failed:
        logging.error("The certificate could not be %s", "renewed. The current one stays in use" if after else "issued")
    # A failed renewal is tried again in an hour, long before the certificate ends.
    sys.exit(0 if after else 1)


if __name__ == "__main__":
    main()
