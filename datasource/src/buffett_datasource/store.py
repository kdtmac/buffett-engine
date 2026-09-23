"""本地磁盘缓存：data/cache/{market}/{ticker}.json。

缓存根目录解析规则：
1. 环境变量 BUFFETT_CACHE_DIR 优先；
2. 否则从 cwd 向上找同时包含 datasource/ 与 engine/ 的目录（即仓库根），
   用其下的 data/cache；
3. 都找不到时用 cwd/data/cache。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .schema import CanonicalFinancials


def cache_root() -> Path:
    env = os.environ.get("BUFFETT_CACHE_DIR")
    if env:
        return Path(env)
    here = Path.cwd().resolve()
    for cand in [here, *here.parents]:
        if (cand / "datasource").is_dir() and (cand / "engine").is_dir():
            return cand / "data" / "cache"
    return here / "data" / "cache"


def cache_path(market: str, ticker: str) -> Path:
    return cache_root() / market.lower() / f"{ticker.lower()}.json"


def save(fin: CanonicalFinancials) -> Path:
    path = cache_path(fin.market, fin.ticker)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(fin.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return path


def load(market: str, ticker: str) -> CanonicalFinancials:
    path = cache_path(market, ticker)
    if not path.exists():
        raise FileNotFoundError(f"缓存不存在: {path}（先运行 fetch）")
    return CanonicalFinancials.model_validate(
        json.loads(path.read_text(encoding="utf-8"))
    )
