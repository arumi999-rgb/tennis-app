from .public_court import PublicCourtAdapter
from .custom_site import CustomSiteAdapter
from .changwon_precision import ChangwonPrecisionAdapter

ADAPTER_MAP = {
    "public_court": PublicCourtAdapter,
    "custom_site": CustomSiteAdapter,
    "changwon_precision": ChangwonPrecisionAdapter,
}
