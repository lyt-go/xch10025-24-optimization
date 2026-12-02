"""业务路由汇总：专用路由必须先于 /api/{module} 动态资源路由注册。"""
from __future__ import annotations

from app.routers import cross_module, recovery, resource

ROUTERS = [cross_module, recovery, resource]
