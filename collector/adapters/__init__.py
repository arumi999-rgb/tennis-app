from .public_court import PublicCourtAdapter
from .custom_site import CustomSiteAdapter
from .site_precision import SitePrecisionAdapter
from .ai_vision import AiVisionAdapter

ADAPTER_MAP = {
    "public_court": PublicCourtAdapter,
    "custom_site": CustomSiteAdapter,
    "site_precision": SitePrecisionAdapter,
    "changwon_precision": SitePrecisionAdapter,
    "ai_vision": AiVisionAdapter,
}
