"""cannsubmit-mcp —— CANNJudge 提交/接返 MCP.

**只有两个接口：**

    submit  上传代码，拿回执
    result  取结果，返回全部可观测与可推导参数

设计取舍：接口越少越稳。上传永远快且幂等；返回可以反复调、越调越全。
"""

__version__ = "1.0.0"

from .client import CJClient
from .config import Config, Lane, load_config
from .errors import (
    AuthError,
    BusyError,
    CJError,
    CooldownError,
    ConfigError,
    EligibilityError,
    NetworkError,
    NotFoundError,
    QuotaError,
    ServerError,
    ThrottleError,
    ValidationError,
)
from .models import Case, Quota, Submission

__all__ = [
    "__version__",
    "CJClient",
    "Config",
    "Lane",
    "load_config",
    "Case",
    "Submission",
    "Quota",
    "CJError",
    "AuthError",
    "QuotaError",
    "CooldownError",
    "EligibilityError",
    "ValidationError",
    "ThrottleError",
    "NetworkError",
    "ServerError",
    "NotFoundError",
    "BusyError",
    "ConfigError",
]
