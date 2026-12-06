from .changwon_sisul import ChangwonSisulAdapter
from .changwon_booking import ChangwonBookingAdapter
from .jinju import JinjuAdapter
from .daegu import DaeguDalseongAdapter
from .ai_vision import AiVisionAdapter

ADAPTER_MAP = {
    "changwon_sisul": ChangwonSisulAdapter,
    "changwon_booking": ChangwonBookingAdapter,
    "jinju": JinjuAdapter,
    "daegu": DaeguDalseongAdapter,
    "ai_vision": AiVisionAdapter,
    "public_court": AiVisionAdapter,
    "custom_site": AiVisionAdapter,
}
