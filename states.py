from aiogram.fsm.state import State, StatesGroup


class CreateDealStates(StatesGroup):
    waiting_role = State()
    waiting_amount = State()
    waiting_description = State()
    waiting_counterparty = State()


class ArbiterStates(StatesGroup):
    waiting_decision = State()
