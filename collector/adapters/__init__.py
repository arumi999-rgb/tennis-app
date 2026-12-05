from .public_court import PublicCourtAdapter
from .custom_site import CustomSiteAdapter

ADAPTER_MAP = {
    "public_court": PublicCourtAdapter,
    "custom_site": CustomSiteAdapter,
}
