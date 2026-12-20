"""Охранники маршрутов расчёта: один набор и для маршрутов, и для флагов кнопок листа (WAY-1a)."""

from typing import Annotated

from fastapi import Depends

from app.deps import Authed, require, require_any

Reader = Annotated[Authed, Depends(require("erp.calc", "read"))]
Builder = Annotated[Authed, Depends(require("erp.calc", "full"))]
ZoneHolder = Annotated[
    Authed, Depends(require_any(("erp.calc.goods", "full"), ("erp.calc.services", "full")))
]
