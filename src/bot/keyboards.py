from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


class JobAction(CallbackData, prefix="j"):
    action: str  # letter | lang | short | applied | skip
    job_id: str


def card_keyboard(job_id: str, done: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📄 Показать Anschreiben", callback_data=JobAction(action="letter", job_id=job_id))
    kb.button(text="🌐 EN / DE", callback_data=JobAction(action="lang", job_id=job_id))
    kb.button(text="✂️ Короче", callback_data=JobAction(action="short", job_id=job_id))
    if not done:
        kb.button(text="✅ Откликнулся", callback_data=JobAction(action="applied", job_id=job_id))
        kb.button(text="⏭ Пропустить", callback_data=JobAction(action="skip", job_id=job_id))
    kb.adjust(1, 2, 2)
    return kb.as_markup()
