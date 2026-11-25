"""Members whose town takes reports in another system than Pinpoint.

A provider is read-only from the hub's side: it supplies a member's categories
at a spot (in the portal's own ServiceDefinition shape, before the hub's
portal_service mapping), its public requests (in the portal's
PublicServiceRequest shape) and their detail, official comments and history.
The resident finishes a report on the provider's own form, which the page
embeds (routing_mode "external_form"); the hub never files for a provider.

Each provider has its own request-id prefix (SCF-<id>), so an id says which
provider to ask. To add a system: implement Provider in its own module,
register it in PROVIDERS and add its name to config.Member.provider.
"""
from __future__ import annotations

import abc
from typing import Any, Dict, List, Optional, Tuple


class ProviderError(Exception):
    """kind: unavailable | busy | not_found"""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class Provider(abc.ABC):
    name: str = ""
    # Request ids this provider's members get, e.g. "SCF-" (matched without regard to case).
    srid_prefix: str = ""
    # Origins the page may frame (the provider's report form), for the CSP.
    frame_origins: Tuple[str, ...] = ()

    def owns_srid(self, srid: str) -> bool:
        return srid.upper().startswith(self.srid_prefix.upper())

    @abc.abstractmethod
    async def services(self, mid: str, lat: float, lng: float) -> List[Dict[str, Any]]:
        """The member's categories at the point, portal-shaped (service_code,
        service_name, description, icon, routing_mode, routing_config).
        Raises ProviderError when nothing (not even a stale copy) is available."""

    @abc.abstractmethod
    def external_form(self, mid: str, code: str) -> Optional[Dict[str, str]]:
        """{url_template, open_url_template, provider_name} for a category code
        this provider takes on its own form, else None."""

    @abc.abstractmethod
    async def public_requests(self, mid: str) -> Optional[List[Dict[str, Any]]]:
        """The member's public requests, PublicServiceRequest-shaped; None when down."""

    @abc.abstractmethod
    async def owner(self, srid: str) -> Optional[str]:
        """The member a request id belongs to, or None."""

    @abc.abstractmethod
    async def detail(self, mid: str, srid: str) -> Optional[Dict[str, Any]]:
        """One request, PublicServiceRequest-shaped plus external_url; None when not found."""

    @abc.abstractmethod
    async def comments(self, mid: str, srid: str) -> Optional[List[Dict[str, Any]]]:
        """Official comments only, RequestComment-shaped; None when not found."""

    @abc.abstractmethod
    async def audit_log(self, mid: str, srid: str) -> Optional[List[Dict[str, Any]]]:
        """The request's history, AuditLogEntry-shaped; None when not found."""

    @abc.abstractmethod
    async def media(self, key: str) -> Optional[Tuple[bytes, str]]:
        """(image bytes, content type) for the hub's media proxy, or None."""

    def health(self) -> Dict[str, Tuple[str, str]]:
        return {}

    async def aclose(self) -> None:
        return None


def build_providers(cfg, geo, transport=None) -> Dict[str, Provider]:
    """One client per provider some member uses; none when every member is a Pinpoint."""
    from .seeclickfix import SeeClickFixClient

    registry = {"seeclickfix": SeeClickFixClient}
    return {name: registry[name](cfg, geo, transport=transport) for name in cfg.providers_in_use()}
