from aiogram import Router

from . import common, deal, arbiter


def setup_routers(router: Router) -> None:
    router.include_router(common.router)
    router.include_router(deal.router)
    router.include_router(arbiter.router)
