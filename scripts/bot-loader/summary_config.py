SUMMARY_TIMEOUT_CATCHUP_S = 600.0
SUMMARY_TIMEOUT_NIGHTLY_S = 60.0
DEFAULT_MAP_TOKENS = 6000

def summary_timeout(catch_up: bool, cfg: dict | None = None) -> float:
    if cfg is None:
        cfg = {}
    
    key = "summary_timeout_catchup_s" if catch_up else "summary_timeout_nightly_s"
    value = cfg.get(key, SUMMARY_TIMEOUT_CATCHUP_S if catch_up else SUMMARY_TIMEOUT_NIGHTLY_S)
    
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"Invalid value for {key}: must be a number > 0")
    
    return float(value)

def map_tokens(cfg: dict | None = None) -> int:
    if cfg is None:
        cfg = {}
    
    key = "map_chunk_tokens"
    value = cfg.get(key, DEFAULT_MAP_TOKENS)
    
    if isinstance(value, bool) or not isinstance(value, int) or value < 500:
        raise ValueError(f"Invalid value for {key}: must be an integer >= 500")
    
    return value
