"""Background processes, each its own run mode and Deployment (infra plan: cluster layout).

- ``abtal worker``: event consumers (ADR-005).
- ``abtal relay``: the outbox relay, one active at a time.

Both serve the shared health endpoints on their own port, so Kubernetes can probe them, and run
their work inside the HTTP app's lifespan, so SIGTERM stops it cleanly.
"""

from abtal.workers.relay import create_relay_app
from abtal.workers.worker import create_worker_app

__all__ = ["create_relay_app", "create_worker_app"]
