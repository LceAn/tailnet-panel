"""Tailnet Panel — a local web dashboard for a Tailscale tailnet.

The panel talks to the local ``tailscaled`` daemon through the ``tailscale``
CLI, so no account login, API token or outbound request is needed just to look
at your devices. Remote device administration is optional and goes through the
official control-plane API.

Public entry point: :func:`tailnet_panel.cli.main`.
"""

__version__ = "1.11.0"
__all__ = ["__version__"]
