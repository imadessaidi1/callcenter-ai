import time
from dataclasses import dataclass, field

@dataclass
class CallSession:
    channel_id: str
    started_ts: float = field(default_factory=time.time)
    turns: int = 0
    active: bool = True
