# -*- coding: utf-8 -*-
"""
Notary Bot (BY, RU) — PTB 20.8
Поддерживаемая схема JSONL (одна карточка в строке):
{
  "id": "kb-001",
  "lang": "ru",
  "jurisdiction": "BY",
  "intent": "Доверенности",
  "subintent": "на продажу квартиры",
  "user_utterances": ["доверенность на продажу квартиры","нужна доверенность для продажи жилья"],
  "short_answer": "Доверенность удостоверяется нотариусом...",
  "what_to_prepare": ["Паспорт доверителя","Данные представителя","Сведения об объекте"],
  "how_to_proceed": ["Запишитесь к нотариусу","Сформулируйте полномочия","Удостоверьте доверенность"],
  "contacts": ["Единая инфолиния БелНП: 7572 (МТС, A1)"],
  "disclaimer": "Информация справочная; обратитесь к нотариусу."
}
"""

import os
import csv
import json
import logging
from pathlib import Path
from datetime import datetime
from difflib import SequenceMatcher
from typing import Dict, List, Tuple, Any

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)

# ====== НАСТРОЙКИ ======
# ВСТАВЬ сюда свой токен (или задай переменную окружения TG_TOKEN)
TG_TOKEN = os.getenv("TG_TOKEN") or "8367368239:AAEb7G6hgQH7S9y90m6lqEUsHNU-U0qrzOA"
KB_PATH  = os.getenv("KB_PATH")  or "notary_qa_500.jsonl"

# Порог похожести (0..1). Ниже — просим уточнить формулировку
MIN_SCORE = 0.28

# Логи в CSV
LOG_DIR = Path("logs")
LOG_DIR.mkdir(exist_ok=True)
LOG_ALL = LOG_DIR / "user_queries.csv"
LOG_LOW = LOG_DIR / "low_score.csv"

# Логирование приложения
logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ====== ГЛОБАЛЬНАЯ БАЗА ======
KB: List[Dict[str, Any]] = []


# ====== УТИЛИТЫ ======
def normalize(s: str) -> str:
    t = str(s or "")
    for _ in range(2):
        t = " ".join(
            t.replace("–","-").replace("—","-").replace("“",'"').replace("”",'"').split()
        )
    return t.strip()


def load_jsonl(path: str) -> List[Dict[str, Any]]:
    data: List[Dict[str, Any]] = []
    p = Path(path)
    if not p.exists():
        logger.warning("KB not found: %s", path)
        return data
    with p.open("r", encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                data.append(obj)
            except Exception as e:
                logger.error("JSON parse error at line %d: %s", i, e)
    return data


def reload_kb() -> int:
    global KB
    KB = load_jsonl(KB_PATH)
    logger.info("KB loaded: %d cards from %s", len(KB), KB_PATH)
    return len(KB)


def best_match(query: str, kb: List[Dict[str, Any]]) -> Tuple[Dict[str, Any] | None, float]:
    """Поиск лучшей карточки по похожести на user_utterances."""
    q = normalize(query).lower()
    best, best_score = None, 0.0
    for item in kb:
        for utt in item.get("user_utterances", []) or []:
            score = SequenceMatcher(None, q, normalize(utt).lower()).ratio()
            if score > best_score:
                best, best_score = item, score
    return best, best_score


def make_keyboard(card_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Список документов", callback_data=f"prep:{card_id}"),
        InlineKeyboardButton("Шаги",              callback_data=f"steps:{card_id}"),
        InlineKeyboardButton("Контакты",          callback_data=f"contacts:{card_id}"),
    ]])


def _csv_write(path: Path, header: List[str], row: List[str]):
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        if new:
            w.writerow(header)
        w.writerow(row)


def log_all(update: Update, text: str, match_id: str | None, score: float):
    u = update.effective_user
    _csv_write(
        LOG_ALL,
        ["ts","user_id","username","first_name","text","match_id","score"],
        [
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            getattr(u, "id", ""),
            getattr(u, "username", ""),
            getattr(u, "first_name", ""),
            text, (match_id or ""), f"{score:.4f}"
        ]
    )


def log_low(update: Update, text: str, match_id: str | None, score: float):
    _csv_write(
        LOG_LOW,
        ["ts","user_id","text","match_id","score"],
        [
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            getattr(update.effective_user, "id", ""),
            text, (match_id or ""), f"{score:.4f}"
        ]
    )


# ====== КОМАНДЫ ======
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Привет! Я бот-справочник по нотариальным вопросам (РБ).\n\n"
        "Примеры:\n"
        "• доверенность на продажу квартиры\n"
        "• как оформить завещание\n"
        "• исполнительная надпись по расписке\n\n"
        "Команды: /help /reload /score <текст> /low"
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"База: {'загружена' if KB else 'НЕ найдена'}\n"
        f"Файл: {KB_PATH}\n\n"
        "Команды:\n"
        "/start — приветствие\n"
        "/help — это сообщение\n"
        "/reload — перечитать базу\n"
        "/score <текст> — какая карточка и score\n"
        "/low — последние запросы с низким score"
    )


async def reload_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    n = reload_kb()
    await update.message.reply_text(f"Перезагрузил базу: {n} карточек.\nФайл: {KB_PATH}")


async def score_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = " ".join(context.args) if context.args else ""
    if not q:
        await update.message.reply_text("Использование: /score ваш текст")
        return
    if not KB:
        await update.message.reply_text("База не загружена. Положите notary_qa_500.jsonl и нажмите /reload.")
        return
    card, sc = best_match(q, KB)
    if not card:
        await update.message.reply_text("Ничего не нашёл.")
        return
    await update.message.reply_text(f"Найдено: id={card.get('id')} | intent={card.get('intent')} | score={sc:.4f}")


async def low_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not LOG_LOW.exists():
        await update.message.reply_text("Пока нет запросов с низким score.")
        return
    lines = LOG_LOW.read_text(encoding="utf-8").splitlines()
    if len(lines) <= 1:
        await update.message.reply_text("Пока нет запросов с низким score.")
        return
    last = lines[1:][-10:]  # последние 10
    out = ["Последние низкие score:"]
    for ln in last:
        try:
            ts, uid, text, cid, score = ln.split(";")
            out.append(f"• {ts} | score={score} | {text}")
        except Exception:
            continue
    await update.message.reply_text("\n".join(out[-20:]))


# ====== ТЕКСТЫ ======
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        user_text = normalize(update.message.text or "")
        if not KB:
            await update.message.reply_text("База не загружена. Положите notary_qa_500.jsonl и нажмите /reload.")
            return

        card, score = best_match(user_text, KB)
        log_all(update, user_text, card.get("id") if card else None, score or 0.0)

        if not card or score < MIN_SCORE:
            log_low(update, user_text, card.get("id") if card else None, score or 0.0)
            await update.message.reply_text(
                "Точнее, пожалуйста: «доверенность на продажу квартиры», «отмена завещания», "
                "«исполнительная надпись по расписке», «согласие на выезд ребёнка» и т.п."
            )
            return

        short = normalize(card.get("short_answer") or "Справка по теме.")
        disc  = normalize(card.get("disclaimer") or "")
        txt = short + "\n\nℹ️ " + (disc or "Это справка. За точной консультацией обращайтесь к нотариусу.")

        await update.message.reply_text(
            txt,
            reply_markup=make_keyboard(card["id"]),
            disable_web_page_preview=True
        )

    except Exception as e:
        logger.exception("on_text error: %s", e)
        await update.message.reply_text("Ошибка обработки сообщения. Нажмите /reload и попробуйте ещё раз.")


# ====== КНОПКИ ======
async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        await query.answer()
        data = (query.data or "")
        action, cid = data.split(":", 1)

        card = next((x for x in KB if x.get("id") == cid), None)
        if not card:
            await query.edit_message_text("Карточка не найдена. Нажмите /reload.")
            return

        if action == "prep":
            items = [normalize(x) for x in (card.get("what_to_prepare") or []) if x]
            text = "📑 Что подготовить:\n" + ("\n".join(f"- {x}" for x in items) or "— список не указан.")
        elif action == "steps":
            steps = [normalize(x) for x in (card.get("how_to_proceed") or []) if x]
            text = "📝 Шаги:\n" + ("\n".join(f"{i+1}. {s}" for i, s in enumerate(steps)) or "— шаги не указаны.")
        else:
            contacts = [normalize(x) for x in (card.get("contacts") or []) if x]
            if not contacts:
                contacts = [
                    "Единая инфолиния БелНП: 7572 (МТС, A1)",
                    "+375 44 592-99-27",
                    "+375 29 114-45-45",
                    "Список нотариусов: belnotary.by (поиск по региону)."
                ]
            text = "📞 Контакты:\n" + "\n".join(f"- {x}" for x in contacts)

        await query.edit_message_text(
            text,
            reply_markup=make_keyboard(card["id"]),
            disable_web_page_preview=True
        )

    except Exception as e:
        logger.exception("on_button error: %s", e)
        await update.effective_message.reply_text("Ошибка обработки кнопки. Нажмите /reload и попробуйте снова.")


# ====== MAIN (PTB 20.8, без asyncio.run) ======
def main():
    if not TG_TOKEN or TG_TOKEN == "ВСТАВЬ_СВОЙ_ТОКЕН_ОТ_BOTFATHER":
        raise RuntimeError("Нет TG_TOKEN — вставьте токен в bot.py или задайте переменную окружения TG_TOKEN")

    reload_kb()

    app = ApplicationBuilder().token(TG_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("reload", reload_cmd))
    app.add_handler(CommandHandler("score", score_cmd))
    app.add_handler(CommandHandler("low", low_cmd))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))

    logger.info("Bot is running…")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
