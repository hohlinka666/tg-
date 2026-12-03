"""Telegram-бот приёма заказов на облепиху. Нужен только Python 3.8+."""
import json
import os
import re
import time
import urllib.request
from datetime import datetime

TOKEN = os.getenv("BOT_TOKEN", "").strip()
# ID раздела "Заказы" (узнать: команда /id в этом разделе)
ORDERS_CHAT_ID = os.getenv("ORDERS_CHAT_ID", "").strip()
ORDERS_TOPIC_ID = os.getenv("ORDERS_TOPIC_ID", "").strip()

PRICE_PER_LITER = 150  # рублей
KG_PER_LITER = 0.6


def price(kg):
    return round(kg / KG_PER_LITER * PRICE_PER_LITER)


# подпись кнопки -> (объём, цена)
PRODUCTS = {f"{kg} кг - {price(kg)} ₽": (f"{kg} кг", price(kg)) for kg in (6, 10)}
VOLUMES = list(PRODUCTS)
DATA_DIR = os.getenv("DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
USERS_FILE = os.path.join(DATA_DIR, "users.json")
CHANGE_PHONE = "Изменить номер"
NEW_ORDER = "Сделать заказ"
CANCEL = "Отмена"
CONFIRM = "Подтвердить"

sessions = {}  # chat_id -> незавершённый заказ


def api(method, **params):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/{method}",
        data=json.dumps(params).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)["result"]


def send(chat_id, text, rows=None):
    params = {"chat_id": chat_id, "text": text}
    if rows:
        params["reply_markup"] = {"keyboard": rows, "resize_keyboard": True}
    api("sendMessage", **params)


def normalize_phone(text):
    """Возвращает номер в виде +7XXXXXXXXXX или None."""
    if not re.fullmatch(r"[\d\s()+\-]+", text or ""):
        return None
    digits = re.sub(r"\D", "", text)
    if len(digits) == 10:
        digits = "7" + digits
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    return None


def load_users():
    try:
        with open(USERS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError:
        print("Файл users.json повреждён, номера будут запрошены заново")
        return {}


def remember_phone(chat_id, phone):
    users = load_users()
    users[str(chat_id)] = phone
    with open(USERS_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(users, f, ensure_ascii=False, indent=2)
    os.replace(USERS_FILE + ".tmp", USERS_FILE)


def ask_phone(chat_id):
    send(chat_id, "Оставьте номер телефона: нажмите кнопку или напишите его.",
         [[{"text": "Отправить мой номер", "request_contact": True}], [CANCEL]])


def ask_address(chat_id, phone=None):
    text = "Напишите адрес доставки: улица, дом, квартира."
    rows = [[CANCEL]]
    if phone:
        text = f"Ваш номер: {phone}\n" + text
        rows = [[CHANGE_PHONE], [CANCEL]]
    send(chat_id, text, rows)


def send_order(text):
    params = {"chat_id": ORDERS_CHAT_ID, "text": text}
    if ORDERS_TOPIC_ID:
        params["message_thread_id"] = int(ORDERS_TOPIC_ID)
    api("sendMessage", **params)


def ask_volume(chat_id):
    sessions[chat_id] = {}
    send(chat_id, "Выберите объём облепихи:", [VOLUMES, [CANCEL]])


def handle(message):
    chat_id = message["chat"]["id"]
    if message["chat"].get("type") != "private":
        # в группе бот отвечает только на /id
        if (message.get("text") or "").startswith("/id"):
            params = {"chat_id": chat_id, "text": f"ID раздела: {chat_id}"}
            if message.get("is_topic_message"):
                params["message_thread_id"] = message["message_thread_id"]
                params["text"] += f"\nID темы: {message['message_thread_id']}"
            api("sendMessage", **params)
        return
    text = (message.get("text") or "").strip()
    user = message.get("from", {})
    order = sessions.get(chat_id)

    if text == "/id":
        send(chat_id, f"Ваш ID: {chat_id}")
    elif text.startswith("/start"):
        sessions.pop(chat_id, None)
        send(chat_id, "Здравствуйте! Здесь можно заказать облепиху:\n" + "\n".join(VOLUMES), [[NEW_ORDER]])
    elif text == CANCEL:
        sessions.pop(chat_id, None)
        send(chat_id, "Заказ отменён.", [[NEW_ORDER]])
    elif text == NEW_ORDER or order is None:
        ask_volume(chat_id)
    elif "volume" not in order:
        if text not in VOLUMES:
            send(chat_id, "Выберите объём кнопкой.", [VOLUMES, [CANCEL]])
            return
        order["volume"], order["price"] = PRODUCTS[text]
        saved = load_users().get(str(chat_id))
        if saved:
            order["phone"] = saved
            ask_address(chat_id, saved)
        else:
            ask_phone(chat_id)
    elif text == CHANGE_PHONE:
        order.pop("phone", None)
        order.pop("address", None)
        ask_phone(chat_id)
    elif "phone" not in order:
        contact = message.get("contact")
        phone = None
        if contact:
            number = contact["phone_number"]
            phone = normalize_phone(number) or "+" + number.lstrip("+")
        else:
            phone = normalize_phone(text)
        if not phone:
            send(chat_id, "Не похоже на номер. Пример: +7 900 123-45-67")
            return
        order["phone"] = phone
        remember_phone(chat_id, phone)
        ask_address(chat_id, phone)
    elif "address" not in order:
        if len(text) < 5 or len(text) > 300 or text.startswith("/") or text == CONFIRM:
            send(chat_id, "Напишите адрес текстом, например: ул. Ленина, 1, кв. 5", [[CANCEL]])
            return
        order["address"] = text
        send(chat_id, f"Ваш заказ:\nОблепиха, {order['volume']}\nЦена: {order['price']} ₽\n"
             f"Телефон: {order['phone']}\nАдрес: {text}\n\nВсё верно?",
             [[CONFIRM], [CHANGE_PHONE], [CANCEL]])
    elif text == CONFIRM:
        name = " ".join(filter(None, [user.get("first_name"), user.get("last_name")]))
        username = user.get("username", "")
        info = (f"НОВЫЙ ЗАКАЗ {datetime.now():%d.%m.%Y %H:%M}\n"
                f"Облепиха: {order['volume']}\nЦена: {order['price']} ₽\n"
                f"Телефон: {order['phone']}\nАдрес: {order['address']}\n"
                f"Клиент: {name}" + (f" @{username}" if username else "") + f"\nID клиента: {chat_id}")
        try:
            if not ORDERS_CHAT_ID:
                raise RuntimeError("не заполнен ORDERS_CHAT_ID")
            send_order(info)
        except Exception as e:
            print("Не удалось отправить заказ в раздел:", e)
            send(chat_id, "Не получилось передать заказ. Нажмите «Подтвердить» ещё раз чуть позже.",
                 [[CONFIRM], [CANCEL]])
            return
        sessions.pop(chat_id, None)
        send(chat_id, "Спасибо! Заказ принят, мы вам позвоним.", [[NEW_ORDER]])
    else:
        send(chat_id, "Нажмите «Подтвердить» или «Отмена».", [[CONFIRM], [CANCEL]])


def main():
    if not TOKEN:
        raise SystemExit("Не задана переменная окружения BOT_TOKEN")
    if not ORDERS_CHAT_ID:
        print("Не задана ORDERS_CHAT_ID: узнайте ID командой /id в разделе заказов")
    os.makedirs(DATA_DIR, exist_ok=True)
    offset = 0
    print("Бот запущен")
    while True:
        try:
            for update in api("getUpdates", offset=offset, timeout=50):
                offset = update["update_id"] + 1
                if "message" in update:
                    handle(update["message"])
        except Exception as e:
            print("Ошибка:", e)
            time.sleep(5)


if __name__ == "__main__":
    main()
